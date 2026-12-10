"use client";

import { FormEvent, useEffect, useMemo, useState } from "react";
import { api, ApiError } from "@/lib/api";
import { pendingReservationApproval, reservationApprovalLabels, reservationCard } from "@/lib/graph-reservations";
import type { GraphResult, Reservation } from "@/lib/types";

type Message = { role: "user" | "assistant"; content: string };
const THREAD_KEY = "dineflow.graph.thread";
const HISTORY_KEY = "dineflow.graph.history";

function safeReservation(value: Reservation | undefined) {
  if (!value) return null;
  return <div className="reservation-conversation-card card" aria-label="Reservation details"><p><strong>{value.reference}</strong></p><p>{value.start_at.replace("T", " ").slice(0, 16)} · {value.party_size} guests · {value.table_name}</p><p className="muted">Status: {value.status}</p></div>;
}

function ReservationCard({ result, onDecision, busy }: { result: GraphResult; onDecision: (decision: "approve" | "reject") => void; busy: boolean }) {
  const card = reservationCard(result);
  const approval = pendingReservationApproval(result);
  const labels = approval ? reservationApprovalLabels(approval.type) : null;
  if (!card) return null;
  if (card.kind === "availability") return <section className="reservation-conversation-card card" aria-label="Available reservation times"><h3>{card.title}</h3><div className="slot-grid">{(result.reservation_slots ?? []).map(slot => <div className="slot" key={slot.start_at}><strong>{slot.start_at.replace("T", " ").slice(0, 16)}</strong><small>{slot.table_name} · {slot.table_capacity} seats</small></div>)}</div></section>;
  if (card.kind === "modification") return <section className="reservation-conversation-card card"><h3>{card.title}</h3><div className="reservation-compare"><div><h4>Current</h4>{safeReservation(card.original)}</div><div><h4>Proposed</h4>{safeReservation(card.proposed)}</div></div>{approval && <ApprovalActions labels={labels!} onDecision={onDecision} busy={busy} />}</section>;
  if (card.kind === "cancellation") return <section className="reservation-conversation-card card"><h3>{card.title}</h3>{safeReservation(card.reservation)}<p className="muted">This action has not happened yet.</p>{approval && <ApprovalActions labels={labels!} onDecision={onDecision} busy={busy} />}</section>;
  if (card.kind === "creation") return <section className="reservation-conversation-card card"><h3>{card.title}</h3>{safeReservation(card.reservation)}<p className="muted">This is a proposal. No reservation has been created.</p>{approval && <ApprovalActions labels={labels!} onDecision={onDecision} busy={busy} />}</section>;
  if (card.kind === "lookup" || card.kind === "result") return <section className="reservation-conversation-card card"><h3>{card.title}</h3>{safeReservation(card.reservation)}</section>;
  return <p className="notice">{result.response}</p>;
}

function ApprovalActions({ labels, onDecision, busy }: { labels: { approve: string; reject: string }; onDecision: (decision: "approve" | "reject") => void; busy: boolean }) {
  return <div className="toolbar" aria-label="Reservation approval controls"><button className="button" type="button" disabled={busy} onClick={() => onDecision("approve")}>{busy ? "Processing…" : labels.approve}</button><button className="button secondary" type="button" disabled={busy} onClick={() => onDecision("reject")}>{labels.reject}</button></div>;
}

export default function GraphConcierge() {
  const [threadId, setThreadId] = useState("");
  const [messages, setMessages] = useState<Message[]>([]);
  const [latest, setLatest] = useState<GraphResult | null>(null);
  const [text, setText] = useState("");
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");
  const approval = useMemo(() => latest ? pendingReservationApproval(latest) : null, [latest]);

  useEffect(() => {
    const storedThread = window.localStorage.getItem(THREAD_KEY) || crypto.randomUUID();
    setThreadId(storedThread);
    const storedHistory = window.localStorage.getItem(HISTORY_KEY);
    if (storedHistory) {
      try { setMessages(JSON.parse(storedHistory) as Message[]); } catch { window.localStorage.removeItem(HISTORY_KEY); }
    }
    api.graphState(storedThread).then(setLatest).catch(() => undefined);
  }, []);

  function persist(next: Message[]) { setMessages(next); window.localStorage.setItem(HISTORY_KEY, JSON.stringify(next.slice(-20))); }
  async function send(event: FormEvent) {
    event.preventDefault(); const message = text.trim();
    if (!message || loading || approval) return;
    const next = [...messages, { role: "user" as const, content: message }]; persist(next); setText(""); setLoading(true); setError("");
    try {
      const result = await api.graphChat({ message, history: next.slice(-10), thread_id: threadId, ordering_channel: "phone" });
      setLatest(result); persist([...next, { role: "assistant", content: result.response }]);
    } catch (cause) { setError(cause instanceof ApiError ? cause.message : "Le Concierge is unavailable just now."); }
    finally { setLoading(false); }
  }
  async function decide(decision: "approve" | "reject") {
    if (!approval || loading) return;
    setLoading(true); setError("");
    try { setLatest(await api.graphResume(threadId, decision, approval.key)); }
    catch (cause) { setError(cause instanceof ApiError ? cause.message : "The approval could not be completed. Please restore the conversation."); }
    finally { setLoading(false); }
  }
  function reset() { const next = crypto.randomUUID(); window.localStorage.setItem(THREAD_KEY, next); window.localStorage.removeItem(HISTORY_KEY); setThreadId(next); setMessages([]); setLatest(null); setError(""); }

  return <main className="shell page"><div className="chat"><p className="eyebrow">✦ Le Concierge</p><h1>Your table’s guide</h1><p className="lead">Ask about the menu, availability, or an existing reservation. Reservation changes always wait for your explicit approval.</p><section aria-live="polite">{messages.map((message, index) => <div className={`message ${message.role}`} key={`${index}-${message.content}`}>{message.content}</div>)}{loading && <div className="message assistant">Checking with the restaurant…</div>}{error && <p className="notice error" role="alert">{error}</p>}{latest && <ReservationCard result={latest} onDecision={decide} busy={loading} />}</section><form className="form-row" onSubmit={send}><input style={{ flex: 1 }} value={text} onChange={event => setText(event.target.value)} disabled={loading || Boolean(approval)} placeholder="Ask Le Concierge…" aria-label="Message Le Concierge"/><button className="button" disabled={loading || Boolean(approval)}>Send</button></form><button type="button" className="text-button" onClick={reset}>Start a new conversation</button></div></main>;
}
