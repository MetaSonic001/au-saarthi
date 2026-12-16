/**
 * Nothing about a conversation is kept in the browser (INTEGRATION.md, COMPLIANCE.md): shared family phones and
 * cyber cafés are common, and history sent back from a browser could be forged. The only thing stored is a random
 * per-tab session id in sessionStorage (api.ts); the server keeps the last few turns for follow-ups, for 30 minutes.
 *
 * An earlier build saved encrypted chats on the device. This removes that data once, wherever it was written.
 */

declare const chrome: any;

const LEGACY_KEY = "au_saarthi_chats_v1";
const LEGACY_DB = "au_saarthi_sec";

export function purgeLegacyHistory(): void {
  try {
    localStorage.removeItem(LEGACY_KEY);
  } catch {
    /* storage blocked: nothing to remove */
  }
  try {
    indexedDB?.deleteDatabase(LEGACY_DB);
  } catch {
    /* IndexedDB unavailable */
  }
  try {
    if (typeof chrome !== "undefined" && chrome?.storage?.local) chrome.storage.local.remove(LEGACY_KEY);
  } catch {
    /* not an extension context */
  }
}
