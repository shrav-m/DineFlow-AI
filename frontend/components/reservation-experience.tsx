"use client";

import { FormEvent, useEffect, useRef, useState } from "react";
import { api, ApiError } from "@/lib/api";
import { bookingAttempt, formatReservationDate, formatReservationTime, isBookingReady, maxReservationDate, restaurantToday } from "@/lib/reservations";
import type { BookingAttempt } from "@/lib/reservations";
import type { Reservation, ReservationSlot } from "@/lib/types";

type Mode = "book" | "manage";

function message(error: unknown, fallback: string): string {
  return error instanceof ApiError ? error.message : fallback;
}

function ReservationDetails({ reservation, timeZone }: { reservation: Reservation; timeZone: string }) {
  return <div className="reservation-details">
    <p className="eyebrow">Reservation confirmed</p>
    <h2>{formatReservationDate(reservation.start_at, timeZone)}</h2>
    <div className="reservation-facts"><span><strong>{formatReservationTime(reservation.start_at, timeZone)}</strong><small>arrival</small></span><span><strong>{reservation.party_size}</strong><small>guests</small></span><span><strong>{reservation.table_name}</strong><small>your table</small></span></div>
    <p className="notice">Reference <strong>{reservation.reference}</strong><br/><span className="muted">Please keep this reference to manage your reservation. No deposit is required.</span></p>
    <p className="muted">Status: {reservation.status}. Your table is held for a 90-minute dining experience.</p>
  </div>;
}

export function ReservationExperience() {
  const [mode, setMode] = useState<Mode>("book");
  const [timeZone, setTimeZone] = useState<string | null>(null);
  const [date, setDate] = useState("");
  const [partySize, setPartySize] = useState(2);
  const [slots, setSlots] = useState<ReservationSlot[]>([]);
  const [slot, setSlot] = useState<ReservationSlot | null>(null);
  const [loadingSlots, setLoadingSlots] = useState(false);
  const [name, setName] = useState("");
  const [contact, setContact] = useState("");
  const [confirmed, setConfirmed] = useState(false);
  const [submission, setSubmission] = useState<Reservation | null>(null);
  const [error, setError] = useState("");
  const [saving, setSaving] = useState(false);
  const requestVersion = useRef(0);
  const retryRef = useRef<{ key: string; payload: BookingAttempt } | null>(null);

  useEffect(() => {
    api.reservationConfiguration().then(configuration => {
      setTimeZone(configuration.time_zone);
      setDate(restaurantToday(configuration.time_zone));
    }).catch(error => setError(message(error, "Unable to load restaurant reservation settings.")));
  }, []);

  useEffect(() => {
    if (!timeZone || !date) return;
    const version = ++requestVersion.current;
    const controller = new AbortController();
    setSlot(null); setConfirmed(false); setError(""); setLoadingSlots(true);
    api.reservationAvailability(date, partySize, controller.signal).then(result => {
      if (version === requestVersion.current) setSlots(result.slots);
    }).catch(error => {
      if (error instanceof DOMException && error.name === "AbortError") return;
      if (version === requestVersion.current) { setSlots([]); setError(message(error, "Unable to check availability just now.")); }
    }).finally(() => { if (version === requestVersion.current) setLoadingSlots(false); });
    return () => controller.abort();
  }, [date, partySize, timeZone]);

  function resetAttempt() { retryRef.current = null; setSubmission(null); }

  async function submitBooking(event: FormEvent) {
    event.preventDefault();
    if (!isBookingReady(slot, name, contact, confirmed) || saving) return;
    const payload = bookingAttempt(retryRef.current?.payload ?? null, {
      guest_name: name.trim(), guest_contact: contact.trim(), start_at: slot!.start_at,
      party_size: partySize,
    });
    retryRef.current = { key: payload.confirmation_key, payload };
    setSaving(true); setError("");
    try { setSubmission(await api.createReservation(payload)); retryRef.current = null; }
    catch (error) {
      const detail = message(error, "We could not confirm your reservation. Please retry; your details are still here.");
      setError(detail);
      if (detail.includes("No suitable table")) { setSlot(null); setConfirmed(false); void refreshAvailability(); }
    } finally { setSaving(false); }
  }

  async function refreshAvailability() {
    const version = ++requestVersion.current; setLoadingSlots(true);
    try { const result = await api.reservationAvailability(date, partySize); if (version === requestVersion.current) setSlots(result.slots); }
    catch (error) { if (version === requestVersion.current) setError(message(error, "Unable to refresh available times.")); }
    finally { if (version === requestVersion.current) setLoadingSlots(false); }
  }

  if (!timeZone) return <main className="shell page reservation-page"><p className="eyebrow">Reservations</p><h1>Preparing your table.</h1>{error ? <p className="notice error" role="alert">{error}</p> : <p className="notice">Loading the restaurant’s local reservation settings…</p>}</main>;
  if (submission) return <main className="shell page reservation-page"><section className="reservation-hero"><p className="eyebrow">A table awaits</p><h1>Merci, {submission.guest_name.split(" ")[0]}.</h1><p className="lead">Your reservation has been recorded by the restaurant.</p></section><section className="reservation-confirmation card"><ReservationDetails reservation={submission} timeZone={timeZone}/><div className="actions"><button className="button" onClick={()=>{ resetAttempt(); setMode("manage"); }}>Manage this reservation</button><button className="button secondary" onClick={()=>{ resetAttempt(); setSlot(null); setConfirmed(false); }}>Book another table</button></div></section></main>;

  return <main className="shell page reservation-page"><section className="reservation-hero"><p className="eyebrow">Reservations</p><h1>A table, held<br/>with care.</h1><p className="lead">Choose your moment. Every reservation is a 90-minute experience, with no deposit required.</p><div className="reservation-switch" role="tablist" aria-label="Reservation options"><button role="tab" aria-selected={mode === "book"} className={mode === "book" ? "active" : ""} onClick={()=>{setMode("book");setError("");}}>Reserve a table</button><button role="tab" aria-selected={mode === "manage"} className={mode === "manage" ? "active" : ""} onClick={()=>{setMode("manage");setError("");}}>Manage a reservation</button></div></section>{mode === "book" ? <section className="reservation-layout"><form className="reservation-form card" onSubmit={submitBooking}><p className="eyebrow">1 · Find your time</p><div className="form-row"><label>Date<input aria-label="Reservation date" type="date" min={restaurantToday(timeZone)} max={maxReservationDate(restaurantToday(timeZone))} value={date} onChange={event=>{setDate(event.target.value);resetAttempt();}} required/></label><label>Guests<select aria-label="Party size" value={partySize} onChange={event=>{setPartySize(Number(event.target.value));resetAttempt();}}>{Array.from({length:8},(_, index)=><option value={index+1} key={index+1}>{index+1} {index===0?"guest":"guests"}</option>)}</select></label></div><p className="muted">Times are shown in the restaurant’s local time ({timeZone}).</p><p className="eyebrow">2 · Choose a seating</p>{loadingSlots?<div className="slot-skeleton" aria-label="Loading available times"><span/><span/><span/><span/></div>:slots.length?<div className="slot-grid" aria-live="polite">{slots.map(current=><button type="button" className={`slot ${slot?.start_at===current.start_at?"selected":""}`} key={current.start_at} onClick={()=>{setSlot(current);setConfirmed(false);resetAttempt();}}><strong>{formatReservationTime(current.start_at,timeZone)}</strong><small>{current.table_name} · {current.table_capacity} seats</small></button>)}</div>:<p className="notice">No tables are available for this date and party size. Try another time or day.</p>}{slot&&<><p className="eyebrow">3 · Your details</p><div className="form-row"><label>Name<input value={name} onChange={event=>{setName(event.target.value);resetAttempt();}} autoComplete="name" required/></label><label>Email or phone<input value={contact} onChange={event=>{setContact(event.target.value);resetAttempt();}} autoComplete="email" required/></label></div><label className="confirm-check"><input type="checkbox" checked={confirmed} onChange={event=>setConfirmed(event.target.checked)}/> I confirm this reservation for {formatReservationTime(slot.start_at,timeZone)} and understand it lasts 90 minutes.</label></>} {error&&<p className="notice error" role="alert">{error}</p>}<button className="button" disabled={!isBookingReady(slot,name,contact,confirmed)||saving}>{saving?"Confirming…":"Confirm reservation"}</button></form><aside className="reservation-summary card"><p className="eyebrow">Your occasion</p>{slot?<><h2>{formatReservationDate(slot.start_at,timeZone)}</h2><p className="summary-time">{formatReservationTime(slot.start_at,timeZone)} · {partySize} guests</p><hr className="rule"/><p>Allocated on confirmation: the smallest suitable table available at that moment.</p><p className="muted">Availability is refreshed at confirmation to keep every reservation fair.</p></>:<p className="muted">Choose a date, party size, and time to see your reservation summary.</p>}</aside></section>:<ReservationManager initialContact={contact} onContactChange={setContact} timeZone={timeZone}/>}</main>;
}

function ReservationManager({ initialContact, onContactChange, timeZone }: { initialContact: string; onContactChange: (value: string) => void; timeZone: string }) {
  const [reference,setReference]=useState(""); const [contact,setContact]=useState(initialContact); const [reservation,setReservation]=useState<Reservation|null>(null); const [error,setError]=useState(""); const [loading,setLoading]=useState(false); const [date,setDate]=useState(restaurantToday(timeZone)); const [party,setParty]=useState(2); const [slots,setSlots]=useState<ReservationSlot[]>([]); const [chosen,setChosen]=useState<ReservationSlot|null>(null); const [confirmChange,setConfirmChange]=useState(false); const [confirmCancel,setConfirmCancel]=useState(false);
  async function lookup(event:FormEvent){event.preventDefault();setLoading(true);setError("");try{const result=await api.lookupReservation(reference.trim(),contact.trim());setReservation(result);setDate(result.start_at.slice(0,10));setParty(result.party_size);onContactChange(contact)}catch(error){setReservation(null);setError(message(error,"We could not find that reservation."));}finally{setLoading(false)}}
  async function loadSlots(){setLoading(true);setError("");try{setSlots((await api.reservationAvailability(date,party)).slots);setChosen(null)}catch(error){setError(message(error,"Unable to find alternative times."));}finally{setLoading(false)}}
  async function reschedule(){if(!reservation||!chosen||!confirmChange)return;setLoading(true);setError("");try{setReservation(await api.modifyReservation(reservation.reference,{guest_contact:contact.trim(),start_at:chosen.start_at,party_size:party}));setChosen(null);setConfirmChange(false)}catch(error){setError(message(error,"We could not update your reservation. Your current booking is unchanged."));await loadSlots()}finally{setLoading(false)}}
  async function cancel(){if(!reservation||!confirmCancel)return;setLoading(true);setError("");try{setReservation(await api.cancelReservation(reservation.reference,contact.trim()));setConfirmCancel(false)}catch(error){setError(message(error,"We could not cancel your reservation."));}finally{setLoading(false)}}
  const editable=reservation?.status==="confirmed";
  return <section className="manage-layout"><form className="card manage-lookup" onSubmit={lookup}><p className="eyebrow">Find your reservation</p><h2>Welcome back.</h2><label>Reservation reference<input value={reference} onChange={event=>setReference(event.target.value)} required/></label><label>Email or phone<input value={contact} onChange={event=>setContact(event.target.value)} required/></label><button className="button" disabled={loading}>{loading?"Looking…":"Find reservation"}</button></form>{error&&<p className="notice error" role="alert">{error}</p>}{reservation&&<div className="manage-result"><section className="card"><ReservationDetails reservation={reservation} timeZone={timeZone}/>{editable?<><hr className="rule"/><p className="eyebrow">Change your plans</p><div className="form-row"><label>New date<input type="date" min={restaurantToday(timeZone)} max={maxReservationDate(restaurantToday(timeZone))} value={date} onChange={event=>setDate(event.target.value)}/></label><label>Guests<select value={party} onChange={event=>setParty(Number(event.target.value))}>{Array.from({length:8},(_,i)=><option value={i+1} key={i+1}>{i+1}</option>)}</select></label><button type="button" className="button secondary" onClick={loadSlots} disabled={loading}>Find available times</button></div>{slots.length>0&&<div className="slot-grid">{slots.map(item=><button type="button" className={`slot ${chosen?.start_at===item.start_at?"selected":""}`} key={item.start_at} onClick={()=>{setChosen(item);setConfirmChange(false)}}><strong>{formatReservationTime(item.start_at,timeZone)}</strong><small>{item.table_name}</small></button>)}</div>}{chosen&&<label className="confirm-check"><input type="checkbox" checked={confirmChange} onChange={event=>setConfirmChange(event.target.checked)}/> I confirm the new {formatReservationTime(chosen.start_at,timeZone)} reservation.</label>}<button type="button" className="button" disabled={!chosen||!confirmChange||loading} onClick={reschedule}>Confirm new time</button><hr className="rule"/><label className="confirm-check danger-copy"><input type="checkbox" checked={confirmCancel} onChange={event=>setConfirmCancel(event.target.checked)}/> I understand this will cancel my reservation.</label><button type="button" className="button danger" disabled={!confirmCancel||loading} onClick={cancel}>Cancel reservation</button></>:<p className="notice">This reservation is {reservation.status}; no guest changes are available.</p>}</section></div>}</section>;
}
