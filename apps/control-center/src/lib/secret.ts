
export type Secret = { value?: string; username?: string; password?: string; expires?: string }

// The date input gives a local calendar day; the key counts as valid until the end of that day.
export const wire = ({ expires, ...s }: Secret) => ({ ...s, ...(expires ? { expires_at: new Date(`${expires}T23:59:59`).toISOString() } : {}) })
