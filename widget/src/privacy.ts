/**
 * Nothing about a conversation outlives the tab (INTEGRATION.md, COMPLIANCE.md): shared family phones and cyber cafés
 * are common. Chats of the visit are in sessionStorage (history.ts), gone when the tab closes. The server never accepts
 * history from a browser, which could be forged: it keeps its own last few turns of the session.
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
