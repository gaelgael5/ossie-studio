import { useEffect, useState } from 'react'
import { useTranslation } from 'react-i18next'

// Bouton « copier » avec un retour visible : le libellé passe à « ✓ copié »
// (petite animation) pendant un instant, ou dit que la copie a échoué.

/** Durée du retour « copié » avant de revenir au libellé normal. */
export const COPY_FEEDBACK_MS = 1600

/**
 * Copie un texte dans le presse-papier. L'API moderne n'existe que sur une page
 * sûre (HTTPS ou localhost) : sur une instance servie en HTTP, on retombe sur
 * l'ancienne méthode (sélection d'un champ caché + commande « copier »).
 * Rend true si la copie a réussi.
 */
export async function copyText(text: string): Promise<boolean> {
  if (navigator.clipboard && window.isSecureContext) {
    try {
      await navigator.clipboard.writeText(text)
      return true
    } catch {
      // permission refusée : on tente le repli
    }
  }
  const area = document.createElement('textarea')
  area.value = text
  area.setAttribute('readonly', '')
  area.style.position = 'fixed'
  area.style.opacity = '0'
  document.body.appendChild(area)
  area.select()
  let copied = false
  try {
    copied = document.execCommand('copy')
  } catch {
    copied = false
  }
  area.remove()
  return copied
}

type CopyState = 'idle' | 'copied' | 'failed'

/** `icon` : la forme compacte des actions d'un message du compagnon (deux carrés, puis
 * une coche) ; le libellé passe alors en infobulle et en nom accessible.
 * `button` : la forme d'un bouton (`btn btn-sm`), parmi d'autres boutons d'une même ligne
 * d'actions (liste des clichés, ticket f77ca91b) ; `label` remplace alors « copier ».
 * `text` peut être une fonction qui va chercher le texte au clic (« Copier le schéma »,
 * ticket ef6b04ca : le schéma autonome se calcule à la demande, pas à l'ouverture de la
 * fiche) ; si elle échoue, le bouton dit que la copie a échoué. */
export function CopyButton({
  text,
  icon = false,
  button = false,
  label: idle,
}: {
  text: string | (() => Promise<string>)
  icon?: boolean
  button?: boolean
  label?: string
}) {
  const { t } = useTranslation()
  const [state, setState] = useState<CopyState>('idle')

  useEffect(() => {
    if (state === 'idle') return
    const timer = window.setTimeout(() => setState('idle'), COPY_FEEDBACK_MS)
    return () => window.clearTimeout(timer)
  }, [state])

  const copy = async () => {
    let value: string
    try {
      value = typeof text === 'string' ? text : await text()
    } catch {
      setState('failed')
      return
    }
    setState((await copyText(value)) ? 'copied' : 'failed')
  }

  const label = state === 'copied' ? `✓ ${t('copied')}` : state === 'failed' ? t('copyFailed') : (idle ?? t('copy'))
  if (icon) {
    return (
      <button
        type="button"
        className={`icon-action copy-button${state === 'copied' ? ' is-copied' : ''}${state === 'failed' ? ' is-failed' : ''}`}
        aria-label={label}
        title={label}
        onClick={copy}
      >
        {state === 'copied' ? <CheckIcon /> : <CopyIcon />}
      </button>
    )
  }
  return (
    <button
      type="button"
      className={`${button ? 'btn btn-sm' : 'btn-link'} copy-button${state === 'copied' ? ' is-copied' : ''}${state === 'failed' ? ' is-failed' : ''}`}
      onClick={copy}
    >
      {/* Annoncé aux lecteurs d'écran quand le libellé change. */}
      <span aria-live="polite">{label}</span>
    </button>
  )
}

const ICON = {
  width: 16,
  height: 16,
  viewBox: '0 0 24 24',
  fill: 'none',
  stroke: 'currentColor',
  strokeWidth: 2,
  strokeLinecap: 'round' as const,
  strokeLinejoin: 'round' as const,
  'aria-hidden': true,
}

export function CopyIcon() {
  return (
    <svg {...ICON}>
      <rect x="9" y="9" width="12" height="12" rx="2" />
      <path d="M5 15H4a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2h9a2 2 0 0 1 2 2v1" />
    </svg>
  )
}

function CheckIcon() {
  return (
    <svg {...ICON}>
      <path d="M20 6 9 17l-5-5" />
    </svg>
  )
}

export function RetryIcon() {
  return (
    <svg {...ICON}>
      <path d="M3 12a9 9 0 1 0 3-6.7L3 8" />
      <path d="M3 3v5h5" />
    </svg>
  )
}

export function EditIcon() {
  return (
    <svg {...ICON}>
      <path d="M12 20h9" />
      <path d="M16.5 3.5a2.1 2.1 0 0 1 3 3L7 19l-4 1 1-4Z" />
    </svg>
  )
}
