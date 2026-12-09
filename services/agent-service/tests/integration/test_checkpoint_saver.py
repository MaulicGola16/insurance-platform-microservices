"""SqlAlchemyCheckpointSaver against LangGraph's own InMemorySaver: same graph, same history (ADR-0013 §5)."""

import operator
from typing import Annotated, Any, TypedDict

import pytest
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.graph import END, START, StateGraph
from langgraph.types import Command, interrupt
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

from app.services.graph.checkpoint import SqlAlchemyCheckpointSaver


class S(TypedDict, total=False):
    log: Annotated[list[str], operator.add]
    approved: bool


def _graph(saver: Any) -> Any:
    def first(_s: S) -> dict[str, Any]:
        return {"log": ["first"]}

    def ask(_s: S) -> dict[str, Any]:
        return {"approved": bool(interrupt({"question": "ok?"})), "log": ["asked"]}

    g = StateGraph(S)
    g.add_node("first", first)
    g.add_node("ask", ask)
    g.add_edge(START, "first")
    g.add_edge("first", "ask")
    g.add_edge("ask", END)
    return g.compile(checkpointer=saver)


async def _run(saver: Any, thread: str) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    graph = _graph(saver)
    config = {"configurable": {"thread_id": thread}}
    paused = await graph.ainvoke({"log": []}, config)
    assert paused["__interrupt__"][0].value == {"question": "ok?"}
    done = await graph.ainvoke(Command(resume=True), config)
    history = [dict(s.values) async for s in graph.aget_state_history(config)]
    return done, history


@pytest.fixture
async def saver(database_url: str) -> Any:
    engine = create_async_engine(database_url)
    async with engine.begin() as conn:
        await conn.execute(text("TRUNCATE graph_checkpoint, graph_checkpoint_blob, graph_checkpoint_write"))
    yield SqlAlchemyCheckpointSaver(engine)
    await engine.dispose()


async def test_same_results_and_history_as_in_memory_saver(saver: SqlAlchemyCheckpointSaver) -> None:
    expected = await _run(InMemorySaver(), "t1")
    got = await _run(saver, "t1")
    assert got == expected
    assert got[0] == {"log": ["first", "asked"], "approved": True}


async def test_list_filters_before_limit_and_lookup(saver: SqlAlchemyCheckpointSaver) -> None:
    await _run(saver, "t1")
    await _run(saver, "t2")
    cfg = {"configurable": {"thread_id": "t1"}}
    all_t1 = [t async for t in saver.alist(cfg)]
    assert len(all_t1) >= 3
    ids = [t.config["configurable"]["checkpoint_id"] for t in all_t1]
    assert ids == sorted(ids, reverse=True)  # newest first

    assert len([t async for t in saver.alist(cfg, limit=2)]) == 2
    older = [t async for t in saver.alist(cfg, before=all_t1[0].config)]
    assert [t.config["configurable"]["checkpoint_id"] for t in older] == ids[1:]
    inputs = [t async for t in saver.alist(cfg, filter={"source": "input"})]
    assert inputs and all(t.metadata["source"] == "input" for t in inputs)
    everything = [t async for t in saver.alist(None)]
    assert {t.config["configurable"]["thread_id"] for t in everything} == {"t1", "t2"}

    exact = await saver.aget_tuple(all_t1[1].config)
    assert exact is not None and exact.config == all_t1[1].config
    assert exact.parent_config is not None
    one = [t async for t in saver.alist(all_t1[1].config)]
    assert [t.config for t in one] == [all_t1[1].config]
    missing = {"configurable": {"thread_id": "nope", "checkpoint_ns": ""}}
    assert await saver.aget_tuple(missing) is None


async def test_delete_thread_only_touches_that_thread(saver: SqlAlchemyCheckpointSaver) -> None:
    await _run(saver, "t1")
    await _run(saver, "t2")
    await saver.adelete_thread("t1")
    assert await saver.aget_tuple({"configurable": {"thread_id": "t1"}}) is None
    assert await saver.aget_tuple({"configurable": {"thread_id": "t2"}}) is not None


def test_versions_increase() -> None:
    saver = SqlAlchemyCheckpointSaver(engine=None)  # type: ignore[arg-type]
    v1 = saver.get_next_version(None, None)
    v2 = saver.get_next_version(v1, None)
    assert v1 < v2 and v2.startswith("0" * 31 + "2.")
    assert saver.get_next_version(5, None).startswith("0" * 31 + "6.")  # type: ignore[arg-type]
