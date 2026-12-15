// Every page shows mutation errors with toast('Erro', errMsg(e)). FastAPI puts three
// shapes in `detail`: a string (HTTPException), a list of objects (pydantic
// validation, 422) or an object. Only a string may reach the toast: React throws
// error #31 on an object child and the whole app unmounts.
export function errMsg(e) {
  const detail = e?.response?.data?.detail
  if (Array.isArray(detail)) {
    const parts = detail.map((item) => {
      if (!item || typeof item !== 'object') return String(item)
      const field = Array.isArray(item.loc) ? item.loc.filter((p) => p !== 'body' && p !== 'query' && p !== 'path').join('.') : ''
      const msg = String(item.msg ?? JSON.stringify(item)).replace(/^Value error, /, '')
      return field ? `${field}: ${msg}` : msg
    })
    return parts.join('; ') || 'Requisição inválida.'
  }
  if (detail && typeof detail === 'object') return String(detail.msg ?? JSON.stringify(detail))
  if (detail) return String(detail)
  return e?.message || String(e)
}
