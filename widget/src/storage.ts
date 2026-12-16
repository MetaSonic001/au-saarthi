/**
 * Encrypted local chat history storage.
 * - Redacts OTP/PIN/CVV/card/Aadhaar patterns via maskCredentials() before persistence.
 * - Encrypts serialized conversations with AES-256-GCM using a non-extractable Web Crypto key stored in IndexedDB.
 * - In extension contexts uses chrome.storage.local (isolated from the host site); otherwise localStorage.
 * - Never writes unencrypted plaintext to persistent storage when Web Crypto is unavailable.
 */

import { maskCredentials } from "./firewall";
import type { Lang, Turn } from "./types";

declare const chrome: any;

export interface StoredChat {
  id: string;
  title: string;
  lang: Lang;
  updatedAt: number;
  turns: Turn[];
}

interface CipherEnvelope {
  v: 1;
  iv: string;
  ct: string;
}

const STORE_KEY = "au_saarthi_chats_v1";
const IDB_NAME = "au_saarthi_sec";
const IDB_STORE = "keys";
const IDB_KEY_ID = "chat-aes-256";
const MAX_CHATS = 20;
const MAX_TURNS = 60;

let memKey: CryptoKey | null = null;
let memFallback: StoredChat[] = [];

function toB64(buf: ArrayBuffer | Uint8Array): string {
  const b = buf instanceof Uint8Array ? buf : new Uint8Array(buf);
  let s = "";
  for (let i = 0; i < b.length; i += 0x8000) s += String.fromCharCode(...b.subarray(i, i + 0x8000));
  return btoa(s);
}

function fromB64(b64: string): Uint8Array<ArrayBuffer> {
  const bin = atob(b64);
  const out = new Uint8Array(bin.length);
  for (let i = 0; i < bin.length; i++) out[i] = bin.charCodeAt(i);
  return out as Uint8Array<ArrayBuffer>;
}

function hasExtStorage(): boolean {
  try {
    return typeof chrome !== "undefined" && !!chrome?.runtime?.id && !!chrome?.storage?.local;
  } catch {
    return false;
  }
}

async function readRaw(): Promise<string | null> {
  if (hasExtStorage()) {
    const r = await chrome.storage.local.get({ [STORE_KEY]: null });
    return typeof r[STORE_KEY] === "string" ? r[STORE_KEY] : null;
  }
  try {
    return localStorage.getItem(STORE_KEY);
  } catch {
    return null;
  }
}

async function writeRaw(val: string | null): Promise<void> {
  if (hasExtStorage()) {
    if (val === null) await chrome.storage.local.remove(STORE_KEY);
    else await chrome.storage.local.set({ [STORE_KEY]: val });
    return;
  }
  try {
    if (val === null) localStorage.removeItem(STORE_KEY);
    else localStorage.setItem(STORE_KEY, val);
  } catch {
    /* ignore quota / disabled storage */
  }
}

function openKeyDb(): Promise<IDBDatabase | null> {
  if (typeof indexedDB === "undefined" || !indexedDB) return Promise.resolve(null);
  return new Promise((resolve) => {
    try {
      const req = indexedDB.open(IDB_NAME, 1);
      req.onupgradeneeded = () => {
        if (!req.result.objectStoreNames.contains(IDB_STORE)) req.result.createObjectStore(IDB_STORE);
      };
      req.onsuccess = () => resolve(req.result);
      req.onerror = () => resolve(null);
    } catch {
      resolve(null);
    }
  });
}

async function idbGetKey(db: IDBDatabase): Promise<CryptoKey | null> {
  return new Promise((resolve) => {
    try {
      const tx = db.transaction(IDB_STORE, "readonly");
      const req = tx.objectStore(IDB_STORE).get(IDB_KEY_ID);
      req.onsuccess = () => resolve((req.result as CryptoKey) || null);
      req.onerror = () => resolve(null);
    } catch {
      resolve(null);
    }
  });
}

async function idbPutKey(db: IDBDatabase, key: CryptoKey): Promise<void> {
  return new Promise((resolve) => {
    try {
      const tx = db.transaction(IDB_STORE, "readwrite");
      tx.objectStore(IDB_STORE).put(key, IDB_KEY_ID);
      tx.oncomplete = () => resolve();
      tx.onerror = () => resolve();
    } catch {
      resolve();
    }
  });
}

async function getAesKey(): Promise<CryptoKey | null> {
  if (typeof crypto === "undefined" || !crypto?.subtle) return null;
  if (memKey) return memKey;
  const db = await openKeyDb();
  if (db) {
    try {
      const existing = await idbGetKey(db);
      if (existing) {
        memKey = existing;
        return existing;
      }
      const created = await crypto.subtle.generateKey({ name: "AES-GCM", length: 256 }, false, ["encrypt", "decrypt"]);
      await idbPutKey(db, created);
      memKey = created;
      return created;
    } finally {
      db.close();
    }
  }
  memKey = await crypto.subtle.generateKey({ name: "AES-GCM", length: 256 }, false, ["encrypt", "decrypt"]);
  return memKey;
}

export function sanitizeTurns(turns: Turn[]): Turn[] {
  return turns
    .slice(-MAX_TURNS)
    .filter((t) => !t.pending)
    .map((t) => ({
      id: t.id,
      role: t.role,
      text: maskCredentials(t.text || "").text,
      ...(t.error ? { error: maskCredentials(t.error).text } : {}),
      ...(t.answer ? { answer: { ...t.answer, text: maskCredentials(t.answer.text || "").text } } : {}),
    }));
}

function makeTitle(turns: Turn[]): string {
  const first = turns.find((t) => t.role === "user")?.text.trim() || "Saved chat";
  return first.length > 56 ? first.slice(0, 55).trimEnd() + "…" : first;
}

async function saveChats(chats: StoredChat[]): Promise<StoredChat[]> {
  const trimmed = chats.slice(0, MAX_CHATS);
  memFallback = trimmed;
  const key = await getAesKey();
  if (!key) return trimmed; // Never write plaintext when Web Crypto is unavailable.
  const iv = crypto.getRandomValues(new Uint8Array(12));
  const plain = new TextEncoder().encode(JSON.stringify(trimmed));
  const ct = await crypto.subtle.encrypt({ name: "AES-GCM", iv }, key, plain);
  const env: CipherEnvelope = { v: 1, iv: toB64(iv), ct: toB64(ct) };
  await writeRaw(JSON.stringify(env));
  return trimmed;
}

export async function loadChats(): Promise<StoredChat[]> {
  const raw = await readRaw();
  if (!raw) return memFallback;
  const key = await getAesKey();
  if (!key) return memFallback;
  try {
    const env = JSON.parse(raw) as CipherEnvelope;
    if (!env || env.v !== 1 || !env.iv || !env.ct) return [];
    const dec = await crypto.subtle.decrypt({ name: "AES-GCM", iv: fromB64(env.iv) }, key, fromB64(env.ct));
    const parsed = JSON.parse(new TextDecoder().decode(dec));
    if (!Array.isArray(parsed)) return [];
    memFallback = parsed;
    return parsed;
  } catch {
    return [];
  }
}

export async function archiveChat(entry: { id: string; lang: Lang; turns: Turn[] }): Promise<StoredChat[]> {
  const clean = sanitizeTurns(entry.turns);
  if (!clean.length) return loadChats();
  const current = await loadChats();
  const item: StoredChat = {
    id: entry.id,
    title: makeTitle(clean),
    lang: entry.lang,
    updatedAt: Date.now(),
    turns: clean,
  };
  const next = [item, ...current.filter((c) => c.id !== entry.id)];
  return saveChats(next);
}

export async function deleteChat(id: string): Promise<StoredChat[]> {
  const current = await loadChats();
  return saveChats(current.filter((c) => c.id !== id));
}

export async function clearChats(): Promise<void> {
  memFallback = [];
  await writeRaw(null);
}
