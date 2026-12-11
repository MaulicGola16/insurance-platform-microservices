import { FormEvent, KeyboardEvent, useEffect, useId, useRef, useState } from 'react';
import './ChatWidget.css';

// Contract: specs/contracts/openapi/assistant.yaml (POST /assistant/chat via the gateway).
const DEFAULT_API = import.meta.env.VITE_API_BASE_URL || 'http://localhost:8080/api';

export type Citation = { documentId: string; title: string; excerpt: string };
export type AgentTask = { id: string; type: string; summary: string; status: string };
export type PendingAction = { type: string; summary: string };
export type ChatResponse = {
  conversationId: string;
  reply: string;
  citations: Citation[];
  toolsUsed: string[];
  task?: AgentTask | null;
  pendingAction?: PendingAction | null;
  agents?: string[];
  blocked: boolean;
  answeredBy?: 'ENGINE' | 'LLM';
  intent?: Intent | null;
  memory?: MemoryUse;
};

// ADR-0014: the in-house engine answers routine questions; memory chips show what it recalled or learned
export type Intent = { name: string; confidence: number };
export type MemoryItem = { type: 'WORKING' | 'EPISODIC' | 'SEMANTIC'; detail: string };
export type MemoryUse = { recalled: MemoryItem[]; learned: MemoryItem[] };
export type Fact = { key: string; label: string; value: string; updatedAt: string };
export type Episode = { conversationId: string; summary: string; updatedAt: string };
export type MemoryView = { facts: Fact[]; episodes: Episode[] };
export type ConversationSummary = { id: string; title: string; updatedAt: string };
type StoredMessage = { role: 'user' | 'assistant'; content: string; citations?: Citation[]; toolsUsed?: string[] };

export const MEMORY_LABELS: Record<MemoryItem['type'], string> = {
  WORKING: 'This chat',
  EPISODIC: 'Earlier chat',
  SEMANTIC: 'About you',
};

type ChatMessage =
  | { id: number; role: 'user'; content: string }
  | {
      id: number;
      role: 'assistant';
      content: string;
      citations: Citation[];
      toolsUsed: string[];
      task?: AgentTask | null;
      pendingAction?: PendingAction | null;
      agents: string[];
      blocked: boolean;
      answeredBy?: 'ENGINE' | 'LLM';
      intent?: Intent | null;
      memory?: MemoryUse;
    };

// ADR-0013: which specialist answered, shown as a small badge under the reply
export const AGENT_LABELS: Record<string, string> = {
  KNOWLEDGE: 'Knowledge',
  PLAN_ADVISOR: 'Plan advisor',
  POLICY_SERVICING: 'Policy servicing',
  CLAIMS_HELP: 'Claims help',
};

export const CUSTOMER_STARTERS = [
  'What does Health Secure Gold cover?',
  "What's the status of my claim?",
  'When is my next premium due?',
  'I want to cancel my policy',
];

type Props = {
  token: string;
  userName: string;
  title?: string;
  starters?: string[];
  apiBase?: string;
};

type ChatBody = { conversationId?: string; message: string; confirmAction?: boolean };

async function postChat(apiBase: string, token: string, body: ChatBody): Promise<ChatResponse> {
  const response = await fetch(`${apiBase}/assistant/chat`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json', Authorization: `Bearer ${token}` },
    body: JSON.stringify(body),
  });
  if (!response.ok) {
    const error = await response.json().catch(() => ({ message: response.statusText }));
    throw new Error(error.message || 'The assistant could not answer right now');
  }
  return await response.json() as ChatResponse;
}

async function memoryRequest(apiBase: string, token: string, path: string, method = 'GET'): Promise<MemoryView | null> {
  const response = await fetch(`${apiBase}/assistant/memory${path}`, { method, headers: { Authorization: `Bearer ${token}` } });
  if (!response.ok && response.status !== 404) throw new Error('Memory is unavailable right now');
  return method === 'GET' ? await response.json() as MemoryView : null;
}

async function getJson<T>(apiBase: string, token: string, path: string): Promise<T> {
  const response = await fetch(`${apiBase}${path}`, { method: 'GET', headers: { Authorization: `Bearer ${token}` } });
  if (!response.ok) throw new Error('Your chats could not be loaded right now');
  return await response.json() as T;
}

const DAY = 86_400_000;

// Sidebar sections like "Today" / "Yesterday" (local time)
export function historyGroup(iso: string, now = new Date()) {
  const start = new Date(now.getFullYear(), now.getMonth(), now.getDate()).getTime();
  const at = new Date(iso).getTime();
  if (at >= start) return 'Today';
  if (at >= start - DAY) return 'Yesterday';
  if (at >= start - 7 * DAY) return 'Previous 7 days';
  return 'Older';
}

function groupHistory(items: ConversationSummary[]) {
  const groups: { label: string; items: ConversationSummary[] }[] = [];
  for (const item of items) {
    const label = historyGroup(item.updatedAt);
    const last = groups[groups.length - 1];
    if (last && last.label === label) last.items.push(item);
    else groups.push({ label, items: [item] });
  }
  return groups;
}

function ExpandIcon({ expanded }: { expanded: boolean }) {
  return expanded ? (
    <svg aria-hidden="true" width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round"><path d="M9 3v6H3M15 3v6h6M9 21v-6H3M15 21v-6h6" /></svg>
  ) : (
    <svg aria-hidden="true" width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round"><path d="M3 9V3h6M21 9V3h-6M3 15v6h6M21 15v6h-6" /></svg>
  );
}

function humanise(code: string) {
  return code.toLowerCase().replace(/_/g, ' ');
}

function ChatIcon() {
  return (
    <svg aria-hidden="true" width="24" height="24" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
      <path d="M21 12a8 8 0 0 1-11.6 7.1L4 20l1-4.6A8 8 0 1 1 21 12Z" />
      <path d="M8.5 12h.01M12 12h.01M15.5 12h.01" />
    </svg>
  );
}

function CloseIcon() {
  return (
    <svg aria-hidden="true" width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round"><path d="M6 6l12 12M18 6 6 18" /></svg>
  );
}

function SendIcon() {
  return (
    <svg aria-hidden="true" width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round"><path d="M22 2 11 13" /><path d="M22 2 15 22l-4-9-9-4 20-7Z" /></svg>
  );
}

export function ChatWidget({ token, userName, title = 'Nexora assistant', starters = CUSTOMER_STARTERS, apiBase = DEFAULT_API }: Props) {
  const [open, setOpen] = useState(false);
  const [messages, setMessages] = useState<ChatMessage[]>([]);
  const [conversationId, setConversationId] = useState<string | undefined>();
  const [draft, setDraft] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [memoryOpen, setMemoryOpen] = useState(false);
  const [memory, setMemory] = useState<MemoryView | null>(null);
  const [confirmForget, setConfirmForget] = useState(false);
  const [expanded, setExpanded] = useState(false);
  const [history, setHistory] = useState<ConversationSummary[]>([]);
  const [search, setSearch] = useState('');
  const [menuFor, setMenuFor] = useState<string | null>(null);
  const [confirmDelete, setConfirmDelete] = useState<string | null>(null);
  const inputRef = useRef<HTMLTextAreaElement>(null);
  const launcherRef = useRef<HTMLButtonElement>(null);
  const listRef = useRef<HTMLDivElement>(null);
  const nextId = useRef(1);
  const inputId = useId();
  const panelId = useId();

  useEffect(() => {
    if (open) inputRef.current?.focus();
  }, [open]);

  useEffect(() => {
    const list = listRef.current;
    if (list && typeof list.scrollTo === 'function') list.scrollTo({ top: list.scrollHeight });
  }, [messages, busy]);

  useEffect(() => {
    if (expanded) void loadHistory();
    // loadHistory only reads props; re-run when full screen opens
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [expanded]);

  async function loadHistory() {
    try {
      const page = await getJson<{ items: ConversationSummary[] }>(apiBase, token, '/assistant/conversations');
      setHistory(page.items || []);
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : 'Your chats could not be loaded right now');
    }
  }

  async function openConversation(id: string) {
    if (busy) return;
    setError('');
    try {
      const conversation = await getJson<{ messages: StoredMessage[] }>(apiBase, token, `/assistant/conversations/${encodeURIComponent(id)}`);
      setMessages(conversation.messages.map((m) => (m.role === 'user'
        ? { id: nextId.current++, role: 'user' as const, content: m.content }
        : { id: nextId.current++, role: 'assistant' as const, content: m.content, citations: m.citations || [], toolsUsed: m.toolsUsed || [], agents: [], blocked: false })));
      setConversationId(id);
      setMemoryOpen(false);
      inputRef.current?.focus();
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : 'Your chats could not be loaded right now');
    }
  }

  // BR-26: delete one of my chats (asks first; permanent)
  async function deleteConversation(id: string) {
    setError('');
    try {
      const response = await fetch(`${apiBase}/assistant/conversations/${encodeURIComponent(id)}`, {
        method: 'DELETE',
        headers: { Authorization: `Bearer ${token}` },
      });
      if (!response.ok && response.status !== 404) throw new Error('That chat could not be deleted right now');
      setHistory((current) => current.filter((c) => c.id !== id));
      setConfirmDelete(null);
      if (id === conversationId) reset();
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : 'That chat could not be deleted right now');
    }
  }

  function close() {
    setOpen(false);
    setExpanded(false);
    launcherRef.current?.focus();
  }

  function reset() {
    setMessages([]);
    setConversationId(undefined);
    setError('');
    setMemoryOpen(false);
    inputRef.current?.focus();
  }

  async function loadMemory() {
    setError('');
    try {
      setMemory(await memoryRequest(apiBase, token, ''));
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : 'Memory is unavailable right now');
    }
  }

  function toggleMemory() {
    setConfirmForget(false);
    if (!memoryOpen) void loadMemory();
    setMemoryOpen(!memoryOpen);
  }

  async function forget(key?: string) {
    setError('');
    try {
      await memoryRequest(apiBase, token, key ? `/facts/${encodeURIComponent(key)}` : '', 'DELETE');
      setConfirmForget(false);
      await loadMemory();
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : 'Memory is unavailable right now');
    }
  }

  // confirmAction answers a pending action (BR-14): true raises the request, false discards it
  async function send(text: string, confirmAction?: boolean) {
    const message = text.trim();
    if (!message || busy) return;
    setError('');
    if (confirmAction === undefined) setDraft('');
    setMessages((current) => [
      ...current.map((m) => (m.role === 'assistant' && m.pendingAction ? { ...m, pendingAction: null } : m)),
      { id: nextId.current++, role: 'user', content: message },
    ]);
    setBusy(true);
    try {
      const result = await postChat(apiBase, token, {
        ...(conversationId ? { conversationId } : {}),
        message,
        ...(confirmAction === undefined ? {} : { confirmAction }),
      });
      setConversationId(result.conversationId);
      setMessages((current) => [...current, {
        id: nextId.current++,
        role: 'assistant',
        content: result.reply,
        citations: result.citations || [],
        toolsUsed: result.toolsUsed || [],
        task: result.task,
        pendingAction: result.pendingAction,
        agents: result.agents || [],
        blocked: Boolean(result.blocked),
        answeredBy: result.answeredBy,
        intent: result.intent,
        memory: result.memory,
      }]);
      if (expanded) void loadHistory();
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : 'The assistant could not answer right now');
    } finally {
      setBusy(false);
      inputRef.current?.focus();
    }
  }

  function onSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    void send(draft);
  }

  function onKeyDown(event: KeyboardEvent<HTMLTextAreaElement>) {
    if (event.key === 'Enter' && !event.shiftKey) {
      event.preventDefault();
      void send(draft);
    }
  }

  function onPanelKeyDown(event: KeyboardEvent<HTMLElement>) {
    if (event.key === 'Escape') {
      event.stopPropagation();
      if (menuFor || confirmDelete) {
        setMenuFor(null);
        setConfirmDelete(null);
      } else if (expanded) setExpanded(false);
      else close();
    }
  }

  return (
    <div className="chat-widget">
      {open && (
        // Escape anywhere inside the dialog closes it; the handler is keyboard support, not an interaction target.
        // eslint-disable-next-line jsx-a11y/no-noninteractive-element-interactions
        <section className={`chat-panel${expanded ? ' expanded' : ''}`} id={panelId} role="dialog" aria-label={title} onKeyDown={onPanelKeyDown}>
          {expanded && (
            <aside className="chat-sidebar" aria-label="Your chats">
              <p className="chat-sidebar-brand"><span aria-hidden="true">✦</span> {title}</p>
              <button type="button" className="chat-new" onClick={reset} disabled={busy}><span aria-hidden="true">+</span> New chat</button>
              <label className="chat-sr" htmlFor={`${panelId}-search`}>Search chats</label>
              <input id={`${panelId}-search`} className="chat-search" type="search" placeholder="Search chats" value={search} onChange={(event) => setSearch(event.target.value)} />
              <nav className="chat-history" aria-label="Recent chats">
                {history.length === 0 && <p className="chat-history-empty">Your chats will appear here.</p>}
                {groupHistory(history.filter((c) => c.title.toLowerCase().includes(search.trim().toLowerCase()))).map((group) => (
                  <section key={group.label} aria-label={group.label}>
                    <h3>{group.label}</h3>
                    <ul>
                      {group.items.map((c) => (
                        <li key={c.id} className={menuFor === c.id || confirmDelete === c.id ? 'active' : undefined}>
                          {confirmDelete === c.id ? (
                            <div className="chat-delete-confirm" role="group" aria-label={`Delete ${c.title}?`}>
                              <span>Delete this chat?</span>
                              <button type="button" className="chat-delete-yes" onClick={() => void deleteConversation(c.id)}>Delete</button>
                              <button type="button" className="chat-delete-no" onClick={() => setConfirmDelete(null)}>Cancel</button>
                            </div>
                          ) : (
                            <>
                              <button type="button" className="chat-history-open" onClick={() => void openConversation(c.id)} aria-current={c.id === conversationId ? 'true' : undefined} title={c.title}>{c.title}</button>
                              <button
                                type="button"
                                className="chat-history-more"
                                aria-label={`Options for ${c.title}`}
                                aria-haspopup="menu"
                                aria-expanded={menuFor === c.id}
                                onClick={() => setMenuFor(menuFor === c.id ? null : c.id)}
                              >
                                <span aria-hidden="true">⋯</span>
                              </button>
                              {menuFor === c.id && (
                                <div className="chat-history-menu" role="menu" aria-label={`Options for ${c.title}`}>
                                  <button type="button" role="menuitem" onClick={() => { setMenuFor(null); setConfirmDelete(c.id); }}>Delete chat</button>
                                </div>
                              )}
                            </>
                          )}
                        </li>
                      ))}
                    </ul>
                  </section>
                ))}
              </nav>
              <button type="button" className="chat-sidebar-memory" onClick={toggleMemory} aria-pressed={memoryOpen}>
                <strong>Memory</strong>
                <small>What I remember about you</small>
              </button>
            </aside>
          )}
          <div className="chat-main">
          <header className="chat-header">
            <div>
              <h2>{title}</h2>
              <p>Answers come from our policy documents and your account.</p>
            </div>
            <div className="chat-header-actions">
              {(!expanded || memoryOpen) && (
                <button type="button" className="chat-text-button" onClick={toggleMemory} aria-pressed={memoryOpen}>{memoryOpen ? 'Back to chat' : 'Memory'}</button>
              )}
              {!expanded && <button type="button" className="chat-text-button" onClick={reset} disabled={busy}>New chat</button>}
              <button type="button" className="chat-icon-button" onClick={() => setExpanded(!expanded)} aria-label={expanded ? 'Exit full screen' : 'Full screen'} aria-pressed={expanded}><ExpandIcon expanded={expanded} /></button>
              <button type="button" className="chat-icon-button" onClick={close} aria-label="Close assistant"><CloseIcon /></button>
            </div>
          </header>

          {memoryOpen && (
            <div className="chat-memory" aria-label="What I remember">
              <h3>What I remember about you</h3>
              {memory === null && <p className="chat-memory-empty">Loading…</p>}
              {memory && memory.facts.length === 0 && memory.episodes.length === 0 && (
                <p className="chat-memory-empty">Nothing yet. Tell me things like “call me in the evening” or “I prefer email”.</p>
              )}
              {memory && memory.facts.length > 0 && (
                <ul className="chat-facts" aria-label="Saved preferences">
                  {memory.facts.map((fact, index) => (
                    <li key={`${fact.key}-${index}`}>
                      <span><strong>{fact.label}:</strong> {fact.value}</span>
                      <button type="button" className="chat-forget" onClick={() => void forget(fact.key)} aria-label={`Forget ${fact.label}`}>Forget</button>
                    </li>
                  ))}
                </ul>
              )}
              {memory && memory.episodes.length > 0 && (
                <>
                  <h4>Earlier conversations</h4>
                  <ul className="chat-episodes">
                    {memory.episodes.map((episode) => (
                      <li key={episode.conversationId}><time dateTime={episode.updatedAt}>{episode.updatedAt.slice(0, 10)}</time> {episode.summary}</li>
                    ))}
                  </ul>
                </>
              )}
              {memory && (memory.facts.length > 0 || memory.episodes.length > 0) && (
                confirmForget ? (
                  <div className="chat-pending-actions">
                    <button type="button" className="chat-confirm" onClick={() => void forget()}>Yes, forget everything</button>
                    <button type="button" className="chat-decline" onClick={() => setConfirmForget(false)}>Keep it</button>
                  </div>
                ) : (
                  <button type="button" className="chat-decline" onClick={() => setConfirmForget(true)}>Forget everything</button>
                )
              )}
              <p className="chat-memory-note">Kept for 180 days. Health, ID and payment details are never remembered.</p>
            </div>
          )}

          <div className="chat-messages" ref={listRef} aria-live="polite" aria-busy={busy} hidden={memoryOpen}>
            {messages.length === 0 && (
              <div className="chat-empty">
                <p>Hi {userName.split(' ')[0]}, how can I help?</p>
                <ul className="chat-starters" aria-label="Suggested questions">
                  {starters.map((starter) => (
                    <li key={starter}><button type="button" onClick={() => void send(starter)} disabled={busy}>{starter}</button></li>
                  ))}
                </ul>
              </div>
            )}
            {messages.map((message) => message.role === 'user' ? (
              <div key={message.id} className="chat-bubble user"><span className="chat-sr">You said: </span>{message.content}</div>
            ) : (
              <div key={message.id} className={`chat-bubble assistant${message.blocked ? ' blocked' : ''}`}>
                <span className="chat-sr">Assistant: </span>
                {message.blocked && <strong className="chat-blocked-label">Request blocked by safety check</strong>}
                <p>{message.content}</p>
                {message.citations.length > 0 && (
                  <ul className="chat-citations" aria-label="Sources">
                    {message.citations.map((citation, index) => (
                      <li key={`${citation.documentId}-${index}`} title={citation.excerpt}>Source: {citation.title}</li>
                    ))}
                  </ul>
                )}
                {message.task && (
                  <div className="chat-task" role="note">
                    <strong>Sent to our team for review</strong>
                    <span>{humanise(message.task.type)} · {humanise(message.task.status)}</span>
                    <small>{message.task.summary}</small>
                  </div>
                )}
                {message.pendingAction && (
                  <div className="chat-pending" role="group" aria-label="Confirm request">
                    <strong>Raise a {humanise(message.pendingAction.type)} request?</strong>
                    {message.pendingAction.summary && <small>{message.pendingAction.summary}</small>}
                    <div className="chat-pending-actions">
                      <button type="button" className="chat-confirm" onClick={() => void send('Yes, raise the request', true)} disabled={busy}>Confirm</button>
                      <button type="button" className="chat-decline" onClick={() => void send('No, cancel', false)} disabled={busy}>Cancel</button>
                    </div>
                  </div>
                )}
                {message.memory && (message.memory.recalled.length > 0 || message.memory.learned.length > 0) && (
                  <ul className="chat-memory-chips" aria-label="Memory used">
                    {message.memory.learned.map((item, index) => <li key={`l${index}`} className="learned">Learned · {item.detail}</li>)}
                    {message.memory.recalled.map((item, index) => <li key={`r${index}`}>{MEMORY_LABELS[item.type]} · {item.detail}</li>)}
                  </ul>
                )}
                {message.answeredBy && (
                  <div className="chat-source">
                    <span className={`chat-engine ${message.answeredBy === 'ENGINE' ? 'own' : 'ai'}`}>
                      {message.answeredBy === 'ENGINE' ? 'Nexora engine · no LLM' : 'AI model'}
                    </span>
                    {message.intent && <span className="chat-intent" title={`Confidence ${Math.round(message.intent.confidence * 100)}%`}>{humanise(message.intent.name)}</span>}
                  </div>
                )}
                {message.agents.length > 0 && (
                  <ul className="chat-agents" aria-label="Answered by">
                    {message.agents.map((agent) => <li key={agent}>{AGENT_LABELS[agent] ?? humanise(agent)}</li>)}
                  </ul>
                )}
                {message.toolsUsed.length > 0 && <small className="chat-tools">Used: {message.toolsUsed.join(', ')}</small>}
              </div>
            ))}
            {busy && <div className="chat-typing" role="status">Assistant is thinking…</div>}
          </div>

          {error && <div className="chat-error" role="alert">{error}</div>}

          <form className="chat-form" onSubmit={onSubmit}>
            <label htmlFor={inputId} className="chat-sr">Message the assistant</label>
            <textarea
              id={inputId}
              ref={inputRef}
              value={draft}
              rows={2}
              maxLength={2000}
              placeholder="Ask about cover, claims or payments…"
              onChange={(event) => setDraft(event.target.value)}
              onKeyDown={onKeyDown}
            />
            <button type="submit" className="chat-send" disabled={busy || !draft.trim()} aria-label="Send message"><SendIcon /></button>
          </form>
          </div>
        </section>
      )}
      {!expanded && <button
        type="button"
        ref={launcherRef}
        className="chat-launcher"
        aria-label={open ? 'Close assistant' : 'Open assistant'}
        aria-expanded={open}
        aria-controls={open ? panelId : undefined}
        onClick={() => (open ? close() : setOpen(true))}
      >
        {open ? <CloseIcon /> : <ChatIcon />}
      </button>}
    </div>
  );
}
