import { createContext, useCallback, useContext, useEffect, useRef, useState, type ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { Icon } from '../components/IconButton'
import { isMac } from '../imports/jsltKeys'
import { GlobalSearchDialog } from './GlobalSearchDialog'
import { isSearchShortcut, shortcutLabel } from './globalSearch'

type Can = (capability?: string | string[]) => boolean

const GlobalSearchContext = createContext<(() => void) | null>(null)

/** Une fenêtre d'Ossie (autre que la recherche) ouverte par-dessus la page garde le
 * clavier : on ne quitte pas un formulaire en cours sur un raccourci. */
function otherDialogOpen(): boolean {
  return document.querySelector('[role="dialog"]:not(.gs-global), dialog[open]') !== null
}

/**
 * La recherche globale, ouverte de n'importe quelle page (décisions de Gael du
 * 16/12/2026) : Ctrl+K ou ⌘K, ou la loupe du bandeau (`GlobalSearchButton`).
 *
 * Le raccourci est écouté sur la fenêtre, en capture : il passe avant les éditeurs de code
 * (Monaco, qui garde Ctrl+K pour ses propres enchaînements) et avant le navigateur, qui ne
 * le reçoit jamais (Firefox y met son champ de recherche web).
 */
export function GlobalSearchProvider({ can, children }: { can: Can; children: ReactNode }) {
  const [open, setOpen] = useState(false)
  // Ctrl+K fenêtre ouverte : la recherche se resélectionne (compteur des demandes).
  const [asked, setAsked] = useState(0)
  const opener = useRef<HTMLElement | null>(null)

  const show = useCallback(() => {
    opener.current = document.activeElement instanceof HTMLElement ? document.activeElement : null
    setOpen(true)
    setAsked((n) => n + 1)
  }, [])

  useEffect(() => {
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.isComposing || !isSearchShortcut(e)) return
      if (!open && otherDialogOpen()) return
      e.preventDefault()
      e.stopPropagation()
      if (e.repeat) return
      show()
    }
    window.addEventListener('keydown', onKeyDown, true)
    return () => window.removeEventListener('keydown', onKeyDown, true)
  }, [open, show])

  const close = useCallback((restoreFocus: boolean) => {
    setOpen(false)
    if (restoreFocus) opener.current?.focus()
  }, [])

  return (
    <GlobalSearchContext.Provider value={show}>
      {children}
      {open ? <GlobalSearchDialog can={can} asked={asked} onClose={close} /> : null}
    </GlobalSearchContext.Provider>
  )
}

/** La loupe du bandeau : ouvre la recherche et montre son raccourci. */
export function GlobalSearchButton() {
  const { t } = useTranslation()
  const open = useContext(GlobalSearchContext)
  if (open === null) return null
  const shortcut = shortcutLabel(isMac())
  return (
    <button
      type="button"
      className="gs-button"
      aria-label={t('gsButtonTitle', { shortcut })}
      title={t('gsButtonTitle', { shortcut })}
      aria-keyshortcuts={isMac() ? 'Meta+K' : 'Control+K'}
      onClick={open}
    >
      <Icon name="search" />
      <kbd className="gs-button-kbd">{shortcut}</kbd>
    </button>
  )
}
