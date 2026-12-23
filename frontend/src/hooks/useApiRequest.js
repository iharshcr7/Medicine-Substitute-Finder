import { useEffect, useRef, useState } from 'react'

/**
 * Run an abortable API request whenever `key` changes.
 * A null key disables the request. Outdated requests are aborted, and the
 * result is only shown when it belongs to the current key.
 */
export function useApiRequest(request, key) {
  const requestRef = useRef(request)
  useEffect(() => {
    requestRef.current = request
  })
  const [result, setResult] = useState({ key: null, data: null, error: null })

  useEffect(() => {
    if (key === null) return undefined
    const controller = new AbortController()
    requestRef.current(controller.signal)
      .then((data) => {
        if (!controller.signal.aborted) setResult({ key, data, error: null })
      })
      .catch((error) => {
        if (!controller.signal.aborted) setResult({ key, data: null, error })
      })
    return () => controller.abort()
  }, [key])

  if (key === null) return { data: null, loading: false, error: null }
  if (result.key !== key) return { data: null, loading: true, error: null }
  return { data: result.data, loading: false, error: result.error }
}
