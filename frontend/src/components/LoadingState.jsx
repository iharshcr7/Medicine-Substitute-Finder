import { LoaderCircle } from 'lucide-react'

export default function LoadingState({ label = 'Loading…' }) {
  return (
    <div className="state-card" role="status" aria-live="polite">
      <LoaderCircle className="spin" size={22} aria-hidden="true" />
      <p>{label}</p>
    </div>
  )
}
