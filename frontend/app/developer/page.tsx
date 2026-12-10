"use client";

import { FormEvent, useEffect, useState } from "react";
import { api, ApiError } from "@/lib/api";
import { pendingReservationApproval, reservationApprovalLabels, reservationCard } from "@/lib/graph-reservations";
import type { GraphResult, Reservation } from "@/lib/types";

const savedThreadKey = "dineflow-graph-thread";
const newThread = () => crypto.randomUUID();

function Facts({ reservation }: { reservation: Reservation }) {
  return <dl className="reservation-facts"><span><small>Reference</small><strong>{reservation.reference}</strong></span><span><small>When</small><strong>{new Date(reservation.start_at).toLocaleString()}</strong></span><span><small>Table</small><strong>{reservation.table_name} · {reservation.party_size} guests</strong></span><span><small>Status</small><strong>{reservation.status.replace("_", " ")}</strong></span></dl>;
}

function ReservationView({ result }: { result: GraphResult }) {
  const card = reservationCard(result);
  if (!card) return null;
  if (card.kind === "availability") return <section className="card reservation-conversation-card"><h2>Available times</h2><div className="slot-grid">{result.reservation_slots?.map(slot => <article className="slot" key={slot.start_at}><strong>{new Date(slot.start_at).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" })}</strong><small>{slot.table_name} · {slot.table_capacity} seats</small></article>)}</div></section>;
  if (card.kind === "modification" && card.original && card.proposed) return <section className="card reservation-conversation-card"><p className="eyebrow">Proposed change</p><div className="reservation-compare"><div><h3>Current reservation</h3><Facts reservation={card.original}/></div><div><h3>Proposed reservation</h3><Facts reservation={card.proposed}/></div></div></section>;
  if (card.reservation) return <section className="card reservation-conversation-card"><p className="eyebrow">{card.kind === "cancellation" ? "Proposed cancellation" : card.kind === "result" ? "Confirmed by DineFlow" : card.title}</p><Facts reservation={card.reservation}/></section>;
  return <p className="notice">{result.response}</p>;
}

export default function DeveloperPage() {
  const [id, setId] = useState(""); const [message, setMessage] = useState("I would like one item from the menu"); const [channel, setChannel] = useState<"waiter" | "qr" | "phone">("qr"); const [table, setTable] = useState("1"); const [result, setResult] = useState<GraphResult | null>(null); const [error, setError] = useState(""); const [working, setWorking] = useState(false);
  useEffect(() => { const restored = window.sessionStorage.getItem(savedThreadKey); if (restored) setId(restored); }, []);
  async function invoke(event: FormEvent) { event.preventDefault(); if (working) return; setWorking(true); setError(""); const threadId = id || newThread(); setId(threadId); window.sessionStorage.setItem(savedThreadKey, threadId); try { setResult(await api.graphChat({ message, history: [], thread_id: threadId, ordering_channel: channel, table_number: channel === "phone" ? undefined : table })); } catch (cause) { setError(cause instanceof ApiError ? cause.message : "Workflow unavailable."); } finally { setWorking(false); } }
  async function decide(decision: "approve" | "reject") { const pending = result && pendingReservationApproval(result); if (!id || !pending || working) return; setWorking(true); setError(""); try { setResult(await api.graphResume(id, decision, pending.key)); } catch (cause) { setError(cause instanceof ApiError ? cause.message : "Unable to resume workflow."); } finally { setWorking(false); } }
  const pending = result && pendingReservationApproval(result); const labels = pending ? reservationApprovalLabels(pending.type) : null; const reservationStatus = result?.submission_status?.startsWith("reservation_") ? result.submission_status.replaceAll("_", " ") : null;
  return <main className="shell page"><p className="eyebrow">Developer / demonstration mode</p><h1>Workflow console</h1><p className="lead">A checkpointed LangGraph conversation. Reservation changes require a separate review and explicit approval.</p><form onSubmit={invoke} className="card"><div className="form-row"><input style={{ flex: 1 }} value={message} onChange={event => setMessage(event.target.value)} aria-label="Graph workflow message"/><select value={channel} onChange={event => setChannel(event.target.value as typeof channel)}><option value="qr">QR</option><option value="waiter">Waiter</option><option value="phone">Phone</option></select>{channel !== "phone" && <input value={table} onChange={event => setTable(event.target.value)} aria-label="Table number"/>}</div><button className="button" disabled={working}>{working ? "Working…" : "Run workflow"}</button></form>{error && <p className="notice error" role="alert">{error}</p>}{result && <section className="section" aria-live="polite"><article className="card"><p className="eyebrow">Thread {result.thread_id}</p><p>{result.response}</p>{result.errors.length > 0 && <p className="notice error">{result.errors.join(" ")}</p>}{reservationStatus && <p className={result.submission_status?.includes("outcome_unknown") ? "notice error" : "notice"}>Reservation status: {reservationStatus}.</p>}{pending && labels && <div className="actions"><button className="button" disabled={working} onClick={() => void decide("approve")}>{labels.approve}</button><button className="button danger" disabled={working} onClick={() => void decide("reject")}>{labels.reject}</button></div>}{result.order_id && <p className="notice">The backend confirmed order #{result.order_id}.</p>}</article><ReservationView result={result}/></section>}</main>;
}
