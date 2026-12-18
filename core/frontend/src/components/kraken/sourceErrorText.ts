export default function sourceErrorText(prefix: string, error: unknown): string {
  // FastAPI answers a validation error with a list as detail, and a timeout gives an empty string
  const detail = (error as { response?: { data?: { detail?: unknown } } })?.response?.data?.detail
  return `${prefix}: ${typeof detail === 'string' && detail ? detail : error}`
}
