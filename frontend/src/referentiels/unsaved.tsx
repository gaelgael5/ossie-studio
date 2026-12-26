import {
  type ReactNode,
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useRef,
  useState,
} from 'react'
import { useTranslation } from 'react-i18next'
import { UNSAFE_DataRouterContext, useBlocker, useLocation } from 'react-router'
import { BusyButton } from '../components/BusyButton'

// Modifications non enregistrées d'un écran (bug 5a6b0213, Gael : « quand on
// switch d'onglet on perd les modifications ; si l'utilisateur essaie de sortir
// de l'écran sans sauver, demande s'il faut sauver avant de quitter »).
// Chaque onglet déclare ce qu'il a de modifié et comment l'enregistrer ; la garde
// de sortie interroge ce registre au moment de quitter.

export interface UnsavedState {
  label: string
  dirty: boolean
  /** Faux quand l'onglet ne peut pas être enregistré en l'état (problèmes, YAML illisible). */
  saveable: boolean
  /** Les paramètres de l'adresse qui désignent ce qui est en cours d'édition : en changer,
   *  même sur le même chemin, c'est le quitter (ticket 0820f4ac, le document ouvert de la
   *  Documentation). Sans eux, seul un changement de chemin retient la navigation. */
  leaveParams?: readonly string[]
  /** Un enregistrement de l'onglet lancé par la page elle-même (son bouton) est en cours
   *  (ticket G8) : le raccourci et les gardes ne lancent pas un second envoi en parallèle.
   *  Ceux que lance le registre (raccourci, bouton du haut, gardes) sont suivis sans lui. */
  saving?: boolean
}

interface Registry {
  entries: Record<string, UnsavedState>
  /** Même registre, tenu à jour sans attendre un rendu : la garde le lit au
   * moment de la navigation (un écran qui vient d'enregistrer puis navigue
   * aussitôt ne doit pas être retenu — bug 62a8c315, objet créé deux fois). */
  live: React.MutableRefObject<Record<string, UnsavedState>>
  set: (id: string, state: UnsavedState | null) => void
  saves: React.MutableRefObject<Record<string, () => Promise<unknown>>>
  /** Abandon des modifications (retour à la version enregistrée), pour « Continuer
   * sans enregistrer » d'un changement d'onglet (bug 9cf80cdb). */
  discards: React.MutableRefObject<Record<string, () => void>>
  /** Vrai le temps d'un `go` de `useSwitchGuard` : la personne vient de répondre à sa
   *  fenêtre, la navigation qui suit ne doit pas la reposer (ticket 0820f4ac). */
  answered: React.MutableRefObject<boolean>
  /** Les enregistrements en cours lancés par le registre (Cmd+S / Ctrl+S, ticket 1d534d68 ;
   *  bouton du haut, gardes, ticket G8), par onglet. */
  saving: React.MutableRefObject<Map<string, Promise<unknown>>>
  /** Les enregistrements en cours que la page a déclarés (`UnsavedState.saving`) : une
   *  promesse tenue à leur fin, pour qu'une garde attende au lieu d'envoyer en parallèle. */
  declared: React.MutableRefObject<Map<string, { done: Promise<void>; end: () => void }>>
}

const UnsavedContext = createContext<Registry | null>(null)

const paramsKey = (state: UnsavedState) => (state.leaveParams ?? []).join('\u0000')

// Les registres qui portent au moins une modification non enregistrée, tous écrans
// confondus : lu hors de React, par le rechargement automatique après un
// redéploiement (bug 77d48dad), qui ne doit pas déclencher la mire de sortie.
const dirtyRegistries = new Set<object>()

/** Vrai si un écran a des modifications non enregistrées. */
export function hasUnsavedChanges(): boolean {
  return dirtyRegistries.size > 0
}

/** Un enregistrement de l'onglet est en cours, quel que soit le geste qui l'a lancé. */
function savingNow(reg: Registry, id: string): boolean {
  return reg.saving.current.has(id) || reg.declared.current.has(id)
}

/**
 * Enregistre l'onglet `id` par le registre (ticket G8). Un enregistrement déjà en cours est
 * attendu au lieu d'en envoyer un second en parallèle. Lancé par le registre, son résultat
 * (ou son échec) est celui-ci. Lancé par la page (`UnsavedState.saving`), on n'en connaît
 * que la fin : l'onglet encore modifié à ce moment (échec, ou frappe faite pendant l'envoi)
 * est enregistré à son tour. La fin se lit au rendu qui la porte, avec l'état « modifié »
 * de ce rendu.
 */
async function saveThrough(reg: Registry, id: string): Promise<unknown> {
  const launched = reg.saving.current.get(id)
  if (launched) return launched
  const declared = reg.declared.current.get(id)
  if (declared) {
    await declared.done
    if (!reg.live.current[id]?.dirty) return undefined
  }
  const save = reg.saves.current[id]
  if (!save) return undefined
  const sent = save()
  reg.saving.current.set(id, sent)
  try {
    return await sent
  } finally {
    if (reg.saving.current.get(id) === sent) reg.saving.current.delete(id)
  }
}

export function UnsavedProvider({ children }: { children: ReactNode }) {
  const [entries, setEntries] = useState<Record<string, UnsavedState>>({})
  const live = useRef<Record<string, UnsavedState>>({})
  const saves = useRef<Record<string, () => Promise<unknown>>>({})
  const discards = useRef<Record<string, () => void>>({})
  const answered = useRef(false)
  const saving = useRef(new Map<string, Promise<unknown>>())
  const declared = useRef(new Map<string, { done: Promise<void>; end: () => void }>())
  const set = useCallback((id: string, state: UnsavedState | null) => {
    const prev = live.current
    if (state?.saving && !declared.current.has(id)) {
      let end = () => {}
      const done = new Promise<void>((resolve) => (end = resolve))
      declared.current.set(id, { done, end })
    } else if (!state?.saving) {
      declared.current.get(id)?.end()
      declared.current.delete(id)
    }
    let next: Record<string, UnsavedState>
    if (state === null) {
      if (!(id in prev)) return
      next = { ...prev }
      delete next[id]
    } else {
      const old = prev[id]
      if (
        old &&
        old.dirty === state.dirty &&
        old.saveable === state.saveable &&
        old.label === state.label &&
        Boolean(old.saving) === Boolean(state.saving) &&
        paramsKey(old) === paramsKey(state)
      )
        return
      next = { ...prev, [id]: state }
    }
    live.current = next
    if (Object.values(next).some((s) => s.dirty)) dirtyRegistries.add(live)
    else dirtyRegistries.delete(live)
    setEntries(next)
  }, [])
  useEffect(() => () => void dirtyRegistries.delete(live), [])
  const value = useMemo(
    () => ({ entries, live, set, saves, discards, answered, saving, declared }),
    [entries, set],
  )
  // La garde de navigation a besoin d'un routeur de données (useBlocker) ; sous
  // un MemoryRouter (tests), seule l'alerte du navigateur reste.
  const dataRouter = useContext(UNSAFE_DataRouterContext)
  return (
    <UnsavedContext.Provider value={value}>
      {children}
      {dataRouter ? <LeaveGuard /> : <BeforeUnload />}
    </UnsavedContext.Provider>
  )
}

/** Déclare l'état d'un onglet ; `save` est relu au moment d'enregistrer.
 * `discard` ramène l'onglet à la version enregistrée (sans lui, l'abandon compte
 * sur le démontage de l'onglet par le changement qui suit).
 * Rend `release` : à appeler juste après un enregistrement réussi suivi d'une
 * navigation immédiate (création), pour que la garde ne la retienne pas. */
export function useUnsaved(
  id: string,
  state: UnsavedState,
  save: () => Promise<unknown>,
  discard?: () => void,
): () => void {
  const registry = useContext(UnsavedContext)
  const set = registry?.set
  const saves = registry?.saves
  const discards = registry?.discards
  useEffect(() => {
    if (saves) saves.current[id] = save
    if (discards) {
      if (discard) discards.current[id] = discard
      else delete discards.current[id]
    }
  })
  const params = paramsKey(state)
  useEffect(() => {
    set?.(id, state)
  }, [set, id, state.label, state.dirty, state.saveable, state.saving, params]) // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(
    () => () => {
      set?.(id, null)
      if (saves) delete saves.current[id]
      if (discards) delete discards.current[id]
    },
    [set, saves, discards, id],
  )
  return () => set?.(id, { ...state, dirty: false })
}

/**
 * Cmd+S / Ctrl+S (ticket : « intercepter command+S et CTRL+S pour enregistrer le
 * modèle du référentiel ») : enregistre les onglets modifiés dont l'identifiant
 * commence par `prefix()` (l'onglet affiché). Toujours intercepté sur l'écran,
 * même sans rien à enregistrer : le navigateur ne propose pas « Enregistrer sous ».
 * Écoute en phase de capture : l'éditeur YAML (Monaco) ne l'avale pas.
 * `quietWhenDialog` (page d'un modèle, ticket fe227f74, piège 6) : une fenêtre ouverte par-dessus
 * l'écran a le clavier, Ctrl+S est retenu (pas de « Enregistrer sous ») mais n'enregistre pas.
 */
export function useSaveShortcut(prefix: () => string, options?: { quietWhenDialog?: boolean }) {
  const registry = useContext(UnsavedContext)
  const latest = useRef({ registry, prefix })
  latest.current = { registry, prefix }
  useEffect(() => {
    const onKeyDown = (e: KeyboardEvent) => {
      if (!(e.metaKey || e.ctrlKey) || e.altKey || e.key.toLowerCase() !== 's') return
      e.preventDefault()
      // Ticket 1d534d68 : la touche tenue répète l'appui ; ce n'est pas un nouvel appui.
      if (e.repeat) return
      if (options?.quietWhenDialog && document.querySelector('[role="dialog"], dialog[open]')) return
      const { registry: reg, prefix: current } = latest.current
      if (!reg) return
      const wanted = current()
      for (const [id, state] of Object.entries(reg.entries)) {
        if (wanted && id.startsWith(wanted) && state.dirty && state.saveable) {
          // Ticket 1d534d68 : rien tant que l'enregistrement lancé par le raccourci n'est
          // pas revenu (comme le bouton, désactivé pendant l'attente). Lu dans une
          // référence : `entries` reste « modifié » jusqu'au rendu qui suit le retour.
          // Ticket G8 : ni pendant un envoi lancé par un autre geste (le bouton de la page,
          // le bouton du haut, une garde).
          if (!reg.saves.current[id] || savingNow(reg, id)) continue
          // L'erreur éventuelle est montrée par l'onglet (même mutation que son bouton).
          saveThrough(reg, id).catch(() => undefined)
        }
      }
    }
    window.addEventListener('keydown', onKeyDown, true)
    return () => window.removeEventListener('keydown', onKeyDown, true)
  }, [])
}

/**
 * Le bouton « Enregistrer » du haut d'un écran (ticket 91ce0a65, Gael : « on a déjà
 * un bouton Enregistrer en haut ») : enregistre, ou rétablit, toutes les
 * modifications des onglets dont l'identifiant commence par l'un des préfixes
 * (type, template et réglages de l'import ouvert…). Chaque onglet montre lui-même
 * l'erreur de son enregistrement.
 */
export function useSaveDirty(prefixes: string[]): {
  dirty: boolean
  saveable: boolean
  busy: boolean
  save: () => Promise<void>
  discard: () => void
} {
  const registry = useContext(UnsavedContext)
  const [busy, setBusy] = useState(false)
  const pick = (entries: Record<string, UnsavedState>) =>
    Object.entries(entries).filter(([id, s]) => s.dirty && prefixes.some((p) => id.startsWith(p)))
  const shown = pick(registry?.entries ?? {})
  return {
    dirty: shown.length > 0,
    saveable: shown.every(([, s]) => s.saveable),
    busy,
    save: async () => {
      if (!registry) return
      setBusy(true)
      try {
        // L'un après l'autre, pas en parallèle (ticket 2c181a9d) : l'import et ses
        // correspondances écrivent la même déclaration, deux écritures concurrentes
        // du brouillon risquaient de s'écraser.
        for (const [id] of pick(registry.live.current)) {
          await saveThrough(registry, id).catch(() => undefined)
        }
      } finally {
        setBusy(false)
      }
    },
    discard: () => {
      if (!registry) return
      for (const [id] of pick(registry.live.current)) registry.discards.current[id]?.()
    },
  }
}

/** Onglets modifiés (identifiants commençant par `prefix`, ou tous). */
export function useDirty(prefix = ''): UnsavedState[] {
  const registry = useContext(UnsavedContext)
  return Object.entries(registry?.entries ?? {})
    .filter(([id, s]) => s.dirty && id.startsWith(prefix))
    .map(([, s]) => s)
}

/**
 * Changement d'onglet (ou d'import) qui dépend de modifications non enregistrées
 * (bug 9cf80cdb, Gael : « on a la sensation qu'on est dans le même écran. si le fait
 * de cliquer sur les onglets nécessite d'enregistrer, il faut la popup »).
 * `guard(prefixes, go)` : sans onglet modifié dont l'identifiant commence par l'un
 * des préfixes, `go` tout de suite ; sinon la fenêtre Rester / Continuer sans
 * enregistrer / Enregistrer et continuer. À rendre : `dialog`.
 */
export function useSwitchGuard(): { guard: (prefixes: string[], go: () => void) => void; dialog: ReactNode } {
  const { t } = useTranslation()
  const registry = useContext(UnsavedContext)
  const [pending, setPending] = useState<{ ids: [string, UnsavedState][]; go: () => void } | null>(null)
  const [saving, setSaving] = useState(false)
  const guard = useCallback(
    (prefixes: string[], go: () => void) => {
      // Lu sur le registre vivant : un onglet qui vient d'enregistrer ne retient pas.
      const ids = Object.entries(registry?.live.current ?? {}).filter(
        ([id, s]) => s.dirty && prefixes.some((p) => id.startsWith(p)),
      )
      if (ids.length === 0) go()
      else setPending({ ids, go })
    },
    [registry],
  )
  if (!pending || !registry) return { guard, dialog: null }
  const { ids } = pending
  // La personne a répondu ; la garde de sortie lit encore l'onglet comme modifié (le
  // registre n'est remis à jour qu'au rendu suivant) et reposerait la question pour la
  // navigation que fait `go`. Le laissez-passer ne dure que l'appel : le blocage est
  // décidé au départ de la navigation, et un `go` qui ne fait qu'ouvrir une fenêtre ne
  // doit pas laisser passer la navigation d'après (ticket 0820f4ac).
  const go = () => {
    registry.answered.current = true
    try {
      pending.go()
    } finally {
      registry.answered.current = false
    }
  }
  const discardAndGo = () => {
    for (const [id] of ids) registry.discards.current[id]?.()
    setPending(null)
    go()
  }
  const saveAndGo = async () => {
    setSaving(true)
    try {
      for (const [id] of ids) await saveThrough(registry, id)
      setPending(null)
      go()
    } catch {
      // L'onglet montre son erreur ; on reste pour la corriger.
      setPending(null)
    } finally {
      setSaving(false)
    }
  }
  const dialog = (
    <UnsavedDialog
      text={t('unsavedSwitchText')}
      entries={ids}
      discardText={t('unsavedSwitchDiscard')}
      saveText={t('unsavedSwitchSave')}
      saving={saving}
      onStay={() => setPending(null)}
      onDiscard={discardAndGo}
      onSave={() => void saveAndGo()}
    />
  )
  return { guard, dialog }
}

/**
 * Fermer une fenêtre de rédaction dont le texte a changé (ticket C12) : la même fenêtre que
 * la garde de sortie, pour ce seul texte. « Enregistrer et quitter » seulement quand la
 * fenêtre enregistre elle-même (`onSave`) ; l'erreur d'un enregistrement reste montrée par
 * la fenêtre de rédaction.
 */
export function UnsavedCloseDialog({
  label,
  saving = false,
  onStay,
  onDiscard,
  onSave,
}: {
  label: string
  saving?: boolean
  onStay: () => void
  onDiscard: () => void
  onSave?: () => void
}) {
  const { t } = useTranslation()
  return (
    <UnsavedDialog
      entries={[['', { label, dirty: true, saveable: true }]]}
      discardText={t('unsavedDiscard')}
      saveText={t('unsavedSave')}
      saving={saving}
      onStay={onStay}
      onDiscard={onDiscard}
      onSave={onSave}
    />
  )
}

function UnsavedDialog({
  text,
  entries,
  discardText,
  saveText,
  saving,
  onStay,
  onDiscard,
  onSave,
}: {
  text?: string
  entries: [string, UnsavedState][]
  discardText: string
  saveText: string
  saving: boolean
  onStay: () => void
  onDiscard: () => void
  onSave?: () => void
}) {
  const { t } = useTranslation()
  const blocking = !onSave || entries.some(([, s]) => !s.saveable)
  return (
    <div role="dialog" aria-label={t('unsavedTitle')} className="dialog-backdrop">
      <div className="panel dialog-panel stack">
        <h2>{t('unsavedTitle')}</h2>
        {text ? <p>{text}</p> : null}
        <ul>
          {entries.map(([id, s]) => (
            <li key={id}>
              {s.label}
              {!s.saveable ? <span className="muted"> — {t('unsavedNotSaveable')}</span> : null}
            </li>
          ))}
        </ul>
        <div className="row">
          <button type="button" className="btn" onClick={onStay}>
            {t('unsavedStay')}
          </button>
          <button type="button" className="btn" onClick={onDiscard}>
            {discardText}
          </button>
          {!blocking ? (
            <BusyButton type="button" busy={saving} className="btn btn-primary" busyText={t('unsavedSaving')} onClick={onSave}>
              {saveText}
            </BusyButton>
          ) : null}
        </div>
      </div>
    </div>
  )
}

function BeforeUnload() {
  const dirty = useDirty().length > 0
  useEffect(() => {
    if (!dirty) return
    // Fermeture ou rechargement de l'onglet du navigateur : seule l'alerte
    // native est possible (on ne peut pas enregistrer depuis elle).
    const onBeforeUnload = (e: BeforeUnloadEvent) => {
      e.preventDefault()
      e.returnValue = ''
    }
    window.addEventListener('beforeunload', onBeforeUnload)
    return () => window.removeEventListener('beforeunload', onBeforeUnload)
  }, [dirty])
  return null
}

function LeaveGuard() {
  const { t } = useTranslation()
  const registry = useContext(UnsavedContext)!
  const dirtyIds = Object.entries(registry.entries).filter(([, s]) => s.dirty)
  const blocker = useBlocker(({ currentLocation, nextLocation }) => {
    const dirty = Object.values(registry.live.current).filter((s) => s.dirty)
    if (dirty.length === 0) return false
    if (currentLocation.pathname !== nextLocation.pathname) return true
    // Même chemin : seul un paramètre déclaré par un onglet modifié compte (ticket
    // 0820f4ac). Retenir tout changement de paramètre ferait surgir la fenêtre sur les
    // filtres et les onglets que d'autres écrans portent dans l'adresse. Déjà demandé par
    // `useSwitchGuard` : on ne repose pas la question.
    if (registry.answered.current) return false
    const before = new URLSearchParams(currentLocation.search)
    const after = new URLSearchParams(nextLocation.search)
    return dirty.some((s) => (s.leaveParams ?? []).some((name) => before.get(name) !== after.get(name)))
  })
  const [saving, setSaving] = useState(false)
  const location = useLocation()
  if (blocker.state !== 'blocked') return <BeforeUnload />
  // Retenu sur le même chemin : on reste sur l'écran, on change seulement ce qu'il montre
  // (autre document) — les mots de la fenêtre d'un changement dans l'écran.
  const switching = blocker.location.pathname === location.pathname
  const saveAndLeave = async () => {
    setSaving(true)
    try {
      for (const [id] of dirtyIds) await saveThrough(registry, id)
      blocker.proceed()
    } catch {
      // L'onglet montre son erreur ; on reste pour la corriger.
      blocker.reset()
    } finally {
      setSaving(false)
    }
  }
  return (
    <UnsavedDialog
      text={t(switching ? 'unsavedSwitchText' : 'unsavedText')}
      entries={dirtyIds}
      discardText={t(switching ? 'unsavedSwitchDiscard' : 'unsavedDiscard')}
      saveText={t(switching ? 'unsavedSwitchSave' : 'unsavedSave')}
      saving={saving}
      onStay={() => blocker.reset()}
      onDiscard={() => blocker.proceed()}
      onSave={() => void saveAndLeave()}
    />
  )
}
