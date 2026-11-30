import { FormEvent, useState } from 'react'
import { ApiError } from './api'
import Icon from './Icon'

export default function Login({
  message,
  onSubmit,
}: {
  message: string
  onSubmit: (password: string) => Promise<void>
}) {
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)

  async function submit(e: FormEvent<HTMLFormElement>) {
    e.preventDefault()
    const password = String(new FormData(e.currentTarget).get('password') ?? '')
    setBusy(true)
    setError('')
    try {
      await onSubmit(password)
    } catch (err) {
      setError(
        err instanceof ApiError && err.status === 401
          ? 'That password is not correct.'
          : 'Could not reach the server. Please try again.',
      )
      setBusy(false)
    }
  }

  return (
    <main className="login-page">
      <section className="login-card">
        <div className="brand">
          <b><Icon name="pulse" /></b>pulse<span>.</span>
        </div>
        <div className="eyebrow">ADMINISTRATOR</div>
        <h1>Welcome back</h1>
        <p>Log in to see your applications, services, team and incidents.</p>
        {(message || error) && (
          <div className={error ? 'login-error' : 'login-info'} role="alert">
            {error || message}
          </div>
        )}
        <form onSubmit={submit}>
          <label>
            Password
            <input name="password" type="password" required autoFocus autoComplete="current-password" />
          </label>
          <button className="primary" type="submit" disabled={busy}>
            {busy ? 'Checking…' : 'Log in →'}
          </button>
        </form>
      </section>
    </main>
  )
}
