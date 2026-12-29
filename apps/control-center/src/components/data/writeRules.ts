// How a new read becomes a version (DatasetIn.write_mode, stored in dataset.source). keys: comma-separated column names.
export type WriteMode = { mode: 'replace' | 'append' | 'upsert'; keys: string }
export const WRITE_REPLACE: WriteMode = { mode: 'replace', keys: '' }

export const keyList = (keys: string) => keys.split(',').map((k) => k.trim()).filter(Boolean)

/** The server's rule: upsert needs 1-10 key columns (each up to 100 characters); other modes take none. */
export function writeModeError(w: WriteMode): string {
  if (w.mode !== 'upsert') return ''
  const k = keyList(w.keys)
  return !k.length ? '키 열을 하나 이상 골라 주세요.' : k.length > 10 ? '키 열은 10개까지예요.' : k.some((x) => x.length > 100) ? '열 이름은 100자까지예요.' : ''
}

/** Request fields for POST /datasets: nothing for replace (the default). */
export const writeModeBody = (w: WriteMode) =>
  w.mode === 'replace' ? {} : { write_mode: w.mode, ...(w.mode === 'upsert' && { key_columns: keyList(w.keys) }) }
