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
export const IPin = () => (
  <svg viewBox="0 0 24 24" {...P} width="14" height="14">
    <path d="M4 20h16M7 16l10-10 2 2-10 10H7v-2Z" />
  </svg>
);
