import { FormEvent, ReactNode } from 'react'

export type Field = {
  name: string
  label: string
  type?: 'text' | 'textarea' | 'select' | 'password'
  options?: [value: string, label: string][]
  required?: boolean
  max?: number
}

export type FormSpec = {
  eyebrow: string
  title: string
  intro: string
  submit: string
  fields: Field[]
  values: Record<string, string>
}

export function Modal({ onClose, children }: { onClose: () => void; children: ReactNode }) {
  return (
    <div className="backdrop" onClick={onClose}>
      <section
        className="modal"
        role="dialog"
        aria-modal="true"
        aria-labelledby="modal-title"
        onClick={(e) => e.stopPropagation()}
      >
        <button className="close" aria-label="Close dialog" onClick={onClose}>
          ×
        </button>
        {children}
      </section>
    </div>
  )
}

function Input({ field, value }: { field: Field; value: string }) {
  const common = { name: field.name, required: field.required, defaultValue: value }
  if (field.type === 'textarea')
    return <textarea {...common} maxLength={field.max} rows={4} />
  if (field.type === 'select')
    return (
      <select {...common}>
        {field.options?.map(([v, text]) => (
          <option key={v} value={v}>
            {text}
          </option>
        ))}
      </select>
    )
  return <input {...common} type={field.type ?? 'text'} maxLength={field.max} />
}

export function FormModal({
  spec,
  onSubmit,
  onClose,
}: {
  spec: FormSpec
  onSubmit: (values: Record<string, string>) => void
  onClose: () => void
}) {
  function submit(e: FormEvent<HTMLFormElement>) {
    e.preventDefault()
    onSubmit(Object.fromEntries(new FormData(e.currentTarget)) as Record<string, string>)
  }
  return (
    <Modal onClose={onClose}>
      <div className="eyebrow">{spec.eyebrow}</div>
      <h2 id="modal-title">{spec.title}</h2>
      <p>{spec.intro}</p>
      <form onSubmit={submit}>
        {spec.fields.map((field) => (
          <label key={field.name}>
            {field.label}
            <Input field={field} value={spec.values[field.name] ?? ''} />
          </label>
        ))}
        <div className="modal-actions">
          <button className="secondary" type="button" onClick={onClose}>
            Cancel
          </button>
          <button className="primary" type="submit">
            {spec.submit}
          </button>
        </div>
      </form>
    </Modal>
  )
}
