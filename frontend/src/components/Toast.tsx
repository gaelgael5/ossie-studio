import { useSyncExternalStore } from 'react'

// Message bref en bas d'écran (ticket 11e4a372 : « à la tentative d'entrée on met un message
// dans un toast »). L'application n'en avait pas : une file au niveau du module, appelable
// depuis un gestionnaire de clic comme depuis un effet, sans fournisseur à monter autour de
// chaque écran. Un seul `<Toaster />`, monté à la racine, l'affiche.

const DURATION_MS = 4000

interface Toast {
  id: number
  message: string
}

let toasts: Toast[] = []
let nextId = 1
const listeners = new Set<() => void>()

function emit() {
  for (const listener of listeners) listener()
}

function dismiss(id: number) {
  toasts = toasts.filter((x) => x.id !== id)
  emit()
}

/** Affiche `message`. Un message déjà à l'écran n'est pas empilé une seconde fois : un double
 * appel (double rendu de développement, clic suivi d'un refus du serveur) ne fait qu'un toast
 * par tentative (critère 6). */
export function showToast(message: string): void {
  if (toasts.some((x) => x.message === message)) return
  const toast = { id: nextId++, message }
  toasts = [...toasts, toast]
  emit()
  setTimeout(() => dismiss(toast.id), DURATION_MS)
}

function subscribe(listener: () => void) {
  listeners.add(listener)
  return () => {
    listeners.delete(listener)
  }
}

export function Toaster() {
  const current = useSyncExternalStore(subscribe, () => toasts)
  if (current.length === 0) return null
  return (
    <div className="toaster" role="status" aria-live="polite">
      {current.map((toast) => (
        <div key={toast.id} className="toast">
          {toast.message}
        </div>
      ))}
    </div>
  )
}

/** Pour les tests : repart d'une file vide. */
export function resetToasts(): void {
  toasts = []
  emit()
}
