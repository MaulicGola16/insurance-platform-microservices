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

  function close() {
    setOpen(false);
    launcherRef.current?.focus();
  }

  function reset() {
    setMessages([]);
    setConversationId(undefined);
    setError('');
    inputRef.current?.focus();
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
      }]);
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
      close();
    }
  }

  return (
    <div className="chat-widget">
      {open && (
        // Escape anywhere inside the dialog closes it; the handler is keyboard support, not an interaction target.
        // eslint-disable-next-line jsx-a11y/no-noninteractive-element-interactions
        <section className="chat-panel" id={panelId} role="dialog" aria-label={title} onKeyDown={onPanelKeyDown}>
          <header className="chat-header">
            <div>
              <h2>{title}</h2>
              <p>Answers come from our policy documents and your account.</p>
            </div>
            <div className="chat-header-actions">
              <button type="button" className="chat-text-button" onClick={reset} disabled={busy}>New chat</button>
              <button type="button" className="chat-icon-button" onClick={close} aria-label="Close assistant"><CloseIcon /></button>
            </div>
          </header>

          <div className="chat-messages" ref={listRef} aria-live="polite" aria-busy={busy}>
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
                      <button type="button" className="chat-text-button" onClick={() => void send('No, cancel', false)} disabled={busy}>Cancel</button>
                    </div>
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
        </section>
      )}
      <button
        type="button"
        ref={launcherRef}
        className="chat-launcher"
        aria-label={open ? 'Close assistant' : 'Open assistant'}
        aria-expanded={open}
        aria-controls={open ? panelId : undefined}
        onClick={() => (open ? close() : setOpen(true))}
      >
        {open ? <CloseIcon /> : <ChatIcon />}
      </button>
    </div>
  );
}
