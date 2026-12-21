const P = { fill: "none", stroke: "currentColor", "stroke-width": 2, "stroke-linecap": "round", "stroke-linejoin": "round", "aria-hidden": "true" } as const;

export const IChat = () => (
  <svg viewBox="0 0 24 24" {...P}>
    <path d="M21 12a8 8 0 0 1-11.6 7.1L4 20l1-4.6A8 8 0 1 1 21 12Z" />
  </svg>
);
export const IClose = () => (
  <svg viewBox="0 0 24 24" {...P}>
    <path d="M6 6l12 12M18 6 6 18" />
  </svg>
);
export const ISend = () => (
  <svg viewBox="0 0 24 24" {...P}>
    <path d="M5 12h14M13 6l6 6-6 6" />
  </svg>
);
export const IMic = () => (
  <svg viewBox="0 0 24 24" {...P}>
    <rect x="9" y="3" width="6" height="11" rx="3" />
    <path d="M5 11a7 7 0 0 0 14 0M12 18v3" />
  </svg>
);
export const ISpeaker = () => (
  <svg viewBox="0 0 24 24" {...P}>
    <path d="M4 10v4h4l5 4V6L8 10H4Z" />
    <path d="M16.5 8.5a5 5 0 0 1 0 7" />
  </svg>
);
export const IUp = () => (
  <svg viewBox="0 0 24 24" {...P}>
    <path d="M7 10v11M3 21h4V10H3v11ZM7 10l4-7c1.5 0 2.5 1 2.5 2.5V9h5.5a2 2 0 0 1 2 2.3l-1.4 7.5A2.5 2.5 0 0 1 17.1 21H7" />
  </svg>
);
export const IDown = () => (
  <svg viewBox="0 0 24 24" {...P} style={{ transform: "rotate(180deg)" }}>
    <path d="M7 10v11M3 21h4V10H3v11ZM7 10l4-7c1.5 0 2.5 1 2.5 2.5V9h5.5a2 2 0 0 1 2 2.3l-1.4 7.5A2.5 2.5 0 0 1 17.1 21H7" />
  </svg>
);
export const IExpand = () => (
  <svg viewBox="0 0 24 24" {...P}>
    <path d="M15 3h6v6M9 21H3v-6M21 3l-7 7M3 21l7-7" />
  </svg>
);
export const INew = () => (
  <svg viewBox="0 0 24 24" {...P}>
    <path d="M12 5v14M5 12h14" />
  </svg>
);
export const IExternal = () => (
  <svg viewBox="0 0 24 24" {...P} width="14" height="14">
    <path d="M14 4h6v6M20 4l-9 9M18 14v5a1 1 0 0 1-1 1H5a1 1 0 0 1-1-1V7a1 1 0 0 1 1-1h5" />
  </svg>
);
export const ICalc = () => (
  <svg viewBox="0 0 24 24" {...P} width="15" height="15">
    <rect x="5" y="3" width="14" height="18" rx="2" />
    <path d="M8 7h8M8 12h1M11.5 12h1M15 12h1M8 16h1M11.5 16h1M15 16h1" />
  </svg>
);
export const IPin = () => (
  <svg viewBox="0 0 24 24" {...P} width="14" height="14">
    <path d="M14 4h6v6M20 4l-9 9" />
    <path d="M18 14v4a2 2 0 0 1-2 2H6a2 2 0 0 1-2-2V8a2 2 0 0 1 2-2h4" />
  </svg>
);
export const ICopy = () => (
  <svg viewBox="0 0 24 24" {...P} width="14" height="14">
    <rect x="9" y="9" width="11" height="11" rx="2" />
    <path d="M5 15H4a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2h9a2 2 0 0 1 2 2v1" />
  </svg>
);
export const ICheck = () => (
  <svg viewBox="0 0 24 24" {...P} width="14" height="14">
    <path d="M20 6 9 17l-5-5" />
  </svg>
);
export const IShare = () => (
  <svg viewBox="0 0 24 24" {...P} width="14" height="14">
    <circle cx="18" cy="5" r="2.5" />
    <circle cx="6" cy="12" r="2.5" />
    <circle cx="18" cy="19" r="2.5" />
    <path d="m8.2 10.7 7.6-4.4M8.2 13.3l7.6 4.4" />
  </svg>
);
export const ISearch = () => (
  <svg viewBox="0 0 24 24" {...P}>
    <circle cx="11" cy="11" r="7" />
    <path d="m20 20-3.5-3.5" />
  </svg>
);
export const IUser = () => (
  <svg viewBox="0 0 24 24" {...P}>
    <circle cx="12" cy="8" r="4" />
    <path d="M5 20a7 7 0 0 1 14 0" />
  </svg>
);
export const IShield = () => (
  <svg viewBox="0 0 24 24" {...P}>
    <path d="M12 3 5 6v6c0 4.5 3 7.8 7 9 4-1.2 7-4.5 7-9V6l-7-3Z" />
    <path d="m9.5 12 1.8 1.8 3.4-3.6" />
  </svg>
);
export const IPeople = () => (
  <svg viewBox="0 0 24 24" {...P}>
    <circle cx="9" cy="8" r="3.2" />
    <path d="M3 19a6 6 0 0 1 12 0" />
    <circle cx="17" cy="9" r="2.4" />
    <path d="M16.5 14a4.5 4.5 0 0 1 4.5 5" />
  </svg>
);
export const IPhone = () => (
  <svg viewBox="0 0 24 24" {...P}>
    <rect x="7" y="2.5" width="10" height="19" rx="2" />
    <path d="M11 18h2" />
  </svg>
);
export const IHeadset = () => (
  <svg viewBox="0 0 24 24" {...P}>
    <path d="M4 13a8 8 0 0 1 16 0" />
    <rect x="3" y="12" width="4" height="6" rx="1.5" />
    <rect x="17" y="12" width="4" height="6" rx="1.5" />
    <path d="M21 16v2a2 2 0 0 1-2 2h-4" />
  </svg>
);
export const IChevron = () => (
  <svg viewBox="0 0 24 24" {...P} width="16" height="16">
    <path d="m9 6 6 6-6 6" />
  </svg>
);
export const IChevDown = () => (
  <svg viewBox="0 0 24 24" {...P} width="14" height="14">
    <path d="m6 9 6 6 6-6" />
  </svg>
);
export const IGlobe = () => (
  <svg viewBox="0 0 24 24" {...P} width="15" height="15">
    <circle cx="12" cy="12" r="9" />
    <ellipse cx="12" cy="12" rx="4" ry="9" />
    <path d="M3.5 9h17M3.5 15h17" />
  </svg>
);
export const IHistory = () => (
  <svg viewBox="0 0 24 24" {...P}>
    <path d="M3 12a9 9 0 1 0 3-6.7L3 8" />
    <path d="M3 3v5h5" />
    <path d="M12 7v5l3 2" />
  </svg>
);
export const ITrash = () => (
  <svg viewBox="0 0 24 24" {...P} width="14" height="14">
    <path d="M4 7h16M9 7V4h6v3M7 7l1 13h8l1-13" />
  </svg>
);

export const IMore = () => (
  <svg viewBox="0 0 24 24" {...P}>
    <circle cx="5" cy="12" r="1.2" />
    <circle cx="12" cy="12" r="1.2" />
    <circle cx="19" cy="12" r="1.2" />
  </svg>
);
export const IDoc = () => (
  <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
    <path d="M14 3H7a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2V8z" />
    <path d="M14 3v5h5M9 13h6M9 17h4" />
  </svg>
);

export const IPercent = () => (
  <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
    <path d="M19 5 5 19" />
    <circle cx="7" cy="7" r="2.5" />
    <circle cx="17" cy="17" r="2.5" />
  </svg>
);
