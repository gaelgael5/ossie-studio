import { createContext, type ReactNode, useCallback, useContext, useEffect, useMemo, useRef, useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useLocation } from 'react-router-dom'
import { api } from '../apiClient'
import type {
  CompanionAttachment,
  CompanionAttachmentInfo,
  CompanionAvailable,
  CompanionContext,
  CompanionEngineChoice,
  CompanionEngineChoiceInput,
  CompanionEvent,
  CompanionMessage,
  CompanionTurnState,
} from '../apiClient'
import { ApiRequestError, isLostResponse } from '../errors'
import { useOptionalWorkspace } from '../workspace'

// État du volet de conversation avec le compagnon (epic « Compagnons », ticket
// 39c6c26c). Tenu AU-DESSUS du routeur (monté une fois dans Layout) : naviguer à
// gauche ne ferme pas le volet, ne vide pas la conversation et ne coupe pas une
// réponse en cours — la requête en flux appartient à ce fournisseur, pas à une page.

export const COMPANION_MIN_WIDTH = 320
export const COMPANION_DEFAULT_WIDTH = 420

type Prefs = { open: boolean; width: number }

/** Une écriture que le compagnon demande à faire (ticket 33ce53bb). */
export type WriteRequest = {
  id: string
  tool: string
  arguments: Record<string, unknown>
  destructive: boolean
  /** Undefined : en attente de la personne. */
  accepted?: boolean
  /** Libellé du MCP supplémentaire visé (ticket e1c4c9ae) ; absent : une primitive d'Ossie-studio. */
  server?: string
}

/** La réponse en cours d'écriture, reconstituée fragment par fragment. */
export type LiveReply = {
  prompt: string
  /** Fichiers joints au message en cours (nom et taille). */
  attachments: CompanionAttachmentInfo[]
  parts: string[]
  pending: string
  tools: { id: string; tool: string; success?: boolean }[]
  confirmations: WriteRequest[]
  error: string | null
  /** Envoi depuis ce volet : nombre de messages stockés et envoyés au moteur connus à
   * l'envoi (`sentMessages`). Absent pour un tour repris à l'ouverture, dont le message
   * est déjà stocké (ticket 84a2fc7b). */
  storedBefore?: number
}

/** Les messages stockés qui ont été envoyés au moteur : sans ceux qui n'y sont jamais
 * partis (refusés, retirés de la file, abandonnés : ticket b44dd67c). */
export function sentMessages(messages: CompanionMessage[]): CompanionMessage[] {
  return messages.filter((message) => !message.unsent)
}

/** Refus écrit dans la conversation (second tour du ticket b44dd67c) : le serveur a rangé
 * le message avec une réponse vide qui porte l'erreur. Le fil le montre une fois la
 * conversation relue ; la saisie reste vide et aucune alerte ne s'ajoute. */
function storedRefusal(error: unknown): boolean {
  return error instanceof ApiRequestError && error.body.error_args?.stored === true
}

/** Où en est un message envoyé (ticket b44dd67c) : `sending` tant que le serveur n'a
 * rien dit, `queued` s'il attend la fin du tour en cours, `live` une fois son tour
 * commencé. */
export type TurnPhase = 'sending' | 'queued' | 'live'

/** Un message envoyé ou repris, et sa réponse. Plusieurs peuvent être en route à la
 * fois (ticket b44dd67c) : chacun est reconnu par l'identifiant donné à l'envoi
 * (`client_turn_id`), pour que la fin de l'un n'efface jamais l'autre. */
export type LiveTurn = LiveReply & {
  key: string
  phase: TurnPhase
  /** Tour fini dont la conversation n'a pas pu être relue (ticket 54859478) : l'heure de
   * l'échec de la relecture. La réponse en cours reste affichée, sans compter comme un
   * tour qui tourne, jusqu'à une relecture réussie. */
  ended?: number
}

/** Le message attend-il encore son tour ? `queued`, ou parti d'ici derrière un autre
 * message pas encore fini : il n'est pas montré comme envoyé au compagnon. `index` : son
 * rang parmi les tours pas encore finis. */
export function waitingTurn(turn: LiveTurn, index: number): boolean {
  if (turn.ended !== undefined) return false
  return turn.phase === 'queued' || (turn.phase === 'sending' && index > 0)
}

/** Les tours qui tournent encore (sans ceux qui ne restent affichés que faute d'une
 * conversation relue). */
export function runningTurns(turns: LiveTurn[]): LiveTurn[] {
  return turns.filter((turn) => turn.ended === undefined)
}

export type SelectedObject = { type: string; key: string }

/** Les onglets du volet droit : le compagnon, et les remarques sur l'objet regardé (epic
 * « Remarques », ticket 1). Le volet (ouvert, largeur) est le même pour tous : il s'ouvre
 * dès qu'un onglet est disponible, même sans compagnon accepté. */
export type DockTab = 'companion' | 'remarks'

type CompanionState = {
  companion: CompanionAvailable | null
  /** Le moteur choisi et les options du sélecteur (ticket 9ab86ed6). */
  engine: CompanionEngineChoice | null
  /** Moteur sur connexion sans choix utilisable : le volet demande de choisir. */
  needsChoice: boolean
  /** Enregistre un autre moteur ou modèle ; le serveur vide la conversation et ferme la session. */
  chooseEngine: (input: CompanionEngineChoiceInput) => Promise<void>
  choosing: boolean
  /** Changement de moteur imposé par les règles (ticket ecde63ad), à expliquer. */
  engineNotice: EngineNotice | null
  dismissEngineNotice: () => void
  /** Échec de l'enregistrement du choix imposé ; `retryImpose` le retente. */
  imposeError: unknown
  retryImpose: () => void
  open: boolean
  width: number
  setOpen: (open: boolean) => void
  /** Les onglets disponibles, dans l'ordre d'affichage ; vide : pas de volet. */
  tabs: DockTab[]
  /** L'onglet montré (toujours l'un de `tabs` quand il y en a). */
  tab: DockTab
  /** Ouvre le volet sur cet onglet. */
  showTab: (tab: DockTab) => void
  /** Un onglet autre que le compagnon se déclare disponible ou non (`useDockTab`). */
  setTabAvailable: (tab: DockTab, available: boolean) => void
  setWidth: (width: number) => void
  messages: CompanionMessage[]
  loading: boolean
  /** Les messages en route, dans l'ordre d'envoi : celui dont le tour tourne, puis ceux
   * qui attendent le leur (ticket b44dd67c). */
  turns: LiveTurn[]
  /** Une écriture attend la personne : signalée sur le bouton, même volet fermé. */
  awaiting: boolean
  decide: (callId: string, accepted: boolean) => Promise<void>
  /** Au moins un message en route (tour en cours ou en attente). */
  sending: boolean
  sendError: unknown
  /** Rend `false` quand le message n'est sûrement pas arrivé au serveur (refus avant le
   * tour, envoi coupé sans tour retrouvé) : la saisie peut alors être rendue. Un message en
   * attente retiré de la file, ou dont le tour n'a pas pu commencer, est arrivé : il est
   * écrit dans la conversation avec son erreur, comme un tour en échec (Gael, 11/12/2026). */
  send: (text: string, attachments?: CompanionAttachment[]) => Promise<boolean>
  reset: () => Promise<void>
  resetting: boolean
  setSelection: (selection: SelectedObject | null) => void
}

const Ctx = createContext<CompanionState | null>(null)

function prefsKey(email: string): string {
  return `ossie.companion.${email}`
}

function readPrefs(email: string): Prefs {
  try {
    const raw = JSON.parse(localStorage.getItem(prefsKey(email)) ?? 'null') as Partial<Prefs> | null
    return { open: raw?.open === true, width: Number(raw?.width) || COMPANION_DEFAULT_WIDTH }
  } catch {
    return { open: false, width: COMPANION_DEFAULT_WIDTH }
  }
}

function writePrefs(email: string, prefs: Prefs): void {
  try {
    localStorage.setItem(prefsKey(email), JSON.stringify(prefs))
  } catch {
    // Stockage indisponible (navigation privée…) : l'état vaut pour la visite.
  }
}

/** Applique un fragment à la réponse en cours (mêmes règles que le stockage côté serveur). */
export function applyEvent<R extends LiveReply>(reply: R, event: CompanionEvent): R {
  switch (event.type) {
    case 'delta':
      return { ...reply, pending: reply.pending + (event.text ?? '') }
    case 'message':
      return { ...reply, parts: [...reply.parts, event.text ?? ''], pending: '' }
    case 'tool_start':
      return { ...reply, tools: [...reply.tools, { id: event.tool_call_id ?? '', tool: event.tool ?? '' }] }
    case 'tool_end':
      return {
        ...reply,
        tools: reply.tools.map((t) => (t.id === event.tool_call_id ? { ...t, success: event.success } : t)),
      }
    case 'confirm':
      return {
        ...reply,
        confirmations: [
          ...reply.confirmations,
          {
            id: event.tool_call_id ?? '',
            tool: event.tool ?? '',
            arguments: event.arguments ?? {},
            destructive: event.destructive === true,
            ...(event.server ? { server: event.server } : {}),
          },
        ],
      }
    case 'confirmed':
      return {
        ...reply,
        confirmations: reply.confirmations.map((c) =>
          c.id === event.tool_call_id ? { ...c, accepted: event.success } : c,
        ),
      }
    case 'error':
      return { ...reply, error: event.code ?? 'companion_turn_failed' }
    default:
      return reply
  }
}

function newTurnId(): string {
  return typeof crypto !== 'undefined' && 'randomUUID' in crypto
    ? crypto.randomUUID()
    : `${Date.now()}-${Math.random().toString(36).slice(2)}`
}

/** Attend `ms`, puis, hors ligne, que le réseau revienne (événement `online`). */
function waitForNetwork(ms: number): Promise<void> {
  return new Promise((resolve) => {
    setTimeout(() => {
      if (typeof navigator === 'undefined' || navigator.onLine !== false) return resolve()
      window.addEventListener('online', () => resolve(), { once: true })
    }, ms)
  })
}

/** Le compagnon du volet (ticket 9ab86ed6) : celui que la personne a choisi s'il est
 * accepté ; sinon le premier où elle est prête (compte relié, ou connexion utilisable) ;
 * sinon le premier. Sans choix enregistré, c'est le comportement d'avant (Copilot). */
export function pickCompanion(
  available: CompanionAvailable[] | undefined,
  engine: CompanionEngineChoice | undefined,
): CompanionAvailable | null {
  // Une réponse qui n'est pas une liste (serveur d'avant, corps vide) ne doit pas faire
  // tomber toute l'application, qui monte ce fournisseur sur chaque page : pas de compagnon.
  if (!Array.isArray(available) || available.length === 0) return null
  // Ticket ecde63ad : un moteur que la règle de la personne ne permet pas (Copilot) n'est
  // pas pris, même relié — le serveur refuserait chacun de ses messages. Tous interdits : le
  // premier reste, pour que le volet puisse dire qu'aucun moteur n'est permis.
  const forbidden = new Set(engine?.forbidden_companions ?? [])
  const permitted = available.filter((c) => !forbidden.has(c.id))
  const pool = permitted.length > 0 ? permitted : available
  const chosen = engine?.choice ? pool.find((c) => c.id === engine.choice?.companion_id) : undefined
  return chosen ?? pool.find((c) => c.linked) ?? pool[0] ?? null
}

/** Le choix imposé par la règle (ticket ecde63ad) reste-t-il à enregistrer ? Pas s'il l'est
 * déjà ; pas non plus pour Copilot sans choix enregistré quand rien n'a changé : c'était déjà
 * le moteur du volet, et l'enregistrer viderait sa conversation pour rien. Copilot imposé :
 * le moteur l'est, pas son modèle — celui que la personne a choisi reste (ticket 6f84fe9f). */
export function imposedToSave(engine: CompanionEngineChoice | null): CompanionEngineChoiceInput | null {
  const imposed = engine?.imposed
  if (!engine || !imposed) return null
  const choice = engine.choice
  const same =
    choice !== null &&
    choice.companion_id === imposed.companion_id &&
    choice.connection_id === imposed.connection_id &&
    (imposed.connection_id === null || choice.model === imposed.model)
  if (engine.valid && same) return null
  if (choice === null && imposed.connection_id === null && !engine.stale) return null
  return imposed.connection_id === null
    ? { companion_id: imposed.companion_id }
    : { companion_id: imposed.companion_id, connection_id: imposed.connection_id, model: imposed.model }
}

/** Ce que le volet dit après un changement de moteur qu'il n'a pas pu faire confirmer
 * (ticket ecde63ad) : bascule sur le seul choix restant, ou nouveau choix après un choix
 * devenu interdit. Dans les deux cas, la conversation a été vidée. */
export type EngineNotice = 'switched' | 'cleared'

export function replyText(reply: { parts: string[]; pending: string }): string {
  return [...reply.parts, ...(reply.pending ? [reply.pending] : [])].join('\n\n')
}

export function CompanionProvider({ email, children }: { email: string; children: ReactNode }) {
  const queryClient = useQueryClient()
  const { pathname } = useLocation()
  const spaceId = useOptionalWorkspace()?.spaceId ?? null
  const [prefs, setPrefs] = useState<Prefs>(() => readPrefs(email))
  const [selection, setSelection] = useState<SelectedObject | null>(null)
  const [chosenTab, setChosenTab] = useState<DockTab>('companion')
  const [extraTabs, setExtraTabs] = useState<DockTab[]>([])
  const setTabAvailable = useCallback((tab: DockTab, available: boolean) => {
    setExtraTabs((list) =>
      available === list.includes(tab) ? list : available ? [...list, tab] : list.filter((t) => t !== tab),
    )
  }, [])
  const [turns, setTurns] = useState<LiveTurn[]>([])
  const [sendError, setSendError] = useState<unknown>(null)
  // Les identifiants des messages suivis ici : un message n'est jamais suivi deux fois.
  const known = useRef(new Set<string>())
  // L'arrivée au serveur du dernier envoi : le suivant part après (ordre d'envoi gardé).
  const arrival = useRef<Promise<void>>(Promise.resolve())
  useEffect(() => {
    setPrefs(readPrefs(email))
  }, [email])
  const update = useCallback(
    (patch: Partial<Prefs>) =>
      setPrefs((p) => {
        const next = { ...p, ...patch }
        writePrefs(email, next)
        return next
      }),
    [email],
  )

  const available = useQuery({ queryKey: ['companions'], queryFn: api.getCompanions })
  const engineQuery = useQuery({ queryKey: ['companion-choice'], queryFn: api.getMyCompanionChoice })
  const engine = engineQuery.data ?? null
  const companion = pickCompanion(available.data, engineQuery.data)
  const id = companion?.id ?? ''
  const needsChoice = Boolean(
    companion?.connection_engine && !(engine?.valid && engine.choice?.companion_id === companion.id),
  )
  const conversationKey = useMemo(() => ['companion-conversation', id], [id])
  const conversation = useQuery({
    queryKey: conversationKey,
    queryFn: () => api.getCompanionConversation(id),
    enabled: Boolean(companion?.linked),
  })

  // L'écran de gauche relit ses données (le brouillon a pu changer), sans toucher à
  // l'état du volet lui-même.
  const refreshScreen = () =>
    queryClient.invalidateQueries({ predicate: (q) => !String(q.queryKey[0]).startsWith('compan') })

  const setPhase = (key: string, phase: TurnPhase) =>
    setTurns((list) => list.map((t) => (t.key === key && t.phase !== phase ? { ...t, phase } : t)))

  /** Applique les fragments reçus à un message et retient le dernier numéro (reprise au
   * suivant). `queued` et `started` (ticket b44dd67c), sans numéro, disent si le message
   * attend son tour. Une erreur avant `started` (retiré de la file, tour qui n'a pas pu
   * commencer) se lit comme celle d'un tour en échec : le serveur a écrit le message et son
   * erreur dans la conversation, relue à la fin (Gael, 11/12/2026 : « je préfère qu'il
   * apparaisse avec l'erreur »). */
  const eventFollower = (key: string) => {
    const confirmed = new Set<string>()
    const follower = {
      key,
      lastSeq: -1,
      /** Passé par la file d'attente : son tour ne commence qu'à `started`. */
      queued: false,
      started: false,
      onEvent: (event: CompanionEvent) => {
        if (event.type === 'queued' || event.type === 'started') {
          if (event.type === 'queued') follower.queued = true
          else follower.started = true
          setPhase(key, follower.started ? 'live' : 'queued')
          return
        }
        if (typeof event.seq === 'number') {
          // Un fragment déjà reçu (reprise qui chevauche) n'est pas rejoué.
          if (event.seq <= follower.lastSeq) return
          follower.lastSeq = event.seq
        }
        // Sans `queued` en tête du flux, le tour a commencé dès l'envoi (chemin immédiat).
        if (!follower.queued) follower.started = true
        // Message en attente qui ne partira pas : retiré par une remise à zéro (peut-être un
        // changement de moteur fait d'un autre onglet), ou refusé au début de son tour (choix
        // devenu inutilisable…). Le choix est relu, comme après un refus avant le tour : le
        // volet montre alors la conversation où le message est écrit, celle du moteur choisi.
        if (event.type === 'error' && !follower.started) {
          void queryClient.invalidateQueries({ queryKey: ['companion-choice'] })
        }
        const live = follower.started
        setTurns((list) =>
          list.map((t) => (t.key === key ? { ...applyEvent(t, event), ...(live ? { phase: 'live' as const } : {}) } : t)),
        )
        if (event.type === 'confirmed' && event.success && event.tool_call_id) confirmed.add(event.tool_call_id)
        // Écriture acceptée et faite : l'écran de gauche relit ses données.
        if (event.type === 'tool_end' && event.success && event.tool_call_id && confirmed.has(event.tool_call_id)) {
          void refreshScreen()
        }
      },
    }
    return follower
  }

  /** Se rebranche à un message jusqu'à la fin de son tour, en attendant le réseau entre
   * deux essais. `target` : son identifiant d'envoi (ticket b44dd67c) ; vide pour un tour
   * envoyé sans, que seul le « dernier tour » désigne. `lost` : l'erreur de l'envoi coupé,
   * rendue si le message n'est pas arrivé au serveur ; `null` à la reprise d'une page
   * rouverte. */
  const resumeTurn = async (follower: ReturnType<typeof eventFollower>, target: string, lost: unknown) => {
    for (let attempt = 0; ; attempt += 1) {
      if (attempt > 0) await waitForNetwork(Math.min(15_000, 1_000 * 2 ** (attempt - 1)))
      try {
        const state = await api.getCompanionTurn(id, target || undefined)
        // Après un envoi coupé, un message inconnu du serveur n'y est pas arrivé (serveur
        // redémarré, tours en mémoire) : l'erreur d'origine, pas un succès muet (ticket
        // f025c3fa). À la reprise d'une page rouverte, il n'y a rien à reprendre. Tout état
        // autre que les trois d'un message connu se lit comme « inconnu ».
        if (state.state !== 'queued' && state.state !== 'running' && state.state !== 'done') {
          if (lost !== null) throw lost
          return
        }
        // Arrivé : en attente (ou retiré de la file sans être parti), ou son tour a commencé.
        if (state.started === false) follower.queued = true
        else follower.started = true
        setPhase(follower.key, follower.started ? 'live' : 'queued')
        if (state.state === 'done' && follower.lastSeq + 1 >= (state.events ?? 0)) return
        await api.streamCompanionTurn(id, follower.lastSeq + 1, follower.onEvent, target || undefined)
        return
      } catch (error) {
        if (error === lost || !isLostResponse(error)) throw error
      }
    }
  }

  /** La réponse stockée remplace celle du message, sans trou à l'écran. Seul ce message
   * quitte la liste : la fin de l'un n'efface pas le suivant (ticket b44dd67c). Le rendu
   * qui retire le message lit déjà la conversation relue (`useQuery` lit le dernier
   * résultat au rendu) : ni bulle en double ni réponse absente entre les deux. Relecture
   * en échec (ticket 54859478) : la réponse en cours reste affichée plutôt que de
   * disparaître, jusqu'à la prochaine relecture réussie. */
  const finishTurn = async (key: string) => {
    await queryClient.invalidateQueries({ queryKey: conversationKey })
    known.current.delete(key)
    const read = queryClient.getQueryState(conversationKey)
    if (read?.status === 'error') {
      const ended = read.errorUpdatedAt
      setTurns((list) => list.map((t) => (t.key === key ? { ...t, ended } : t)))
      return
    }
    setTurns((list) => list.filter((t) => t.key !== key))
  }
  // Un tour resté affiché faute de relecture s'efface dans le rendu même où la
  // conversation relue depuis arrive (ticket 54859478).
  const readAt = conversation.dataUpdatedAt
  const shownTurns = turns.filter((t) => t.ended === undefined || readAt <= t.ended)
  const stale = shownTurns.length < turns.length
  useEffect(() => {
    if (stale) setTurns((list) => list.filter((t) => t.ended === undefined || readAt <= t.ended))
  }, [stale, readAt])

  const send = async (text: string, attachments: CompanionAttachment[] = []): Promise<boolean> => {
    // L'espace regardé n'est pas dans le chemin : joint pour get_current_page (08/12/2026).
    const context: CompanionContext = {
      screen: pathname,
      ...(selection ? { object: selection } : {}),
      ...(spaceId ? { space_id: spaceId } : {}),
    }
    const key = newTurnId()
    known.current.add(key)
    setSendError(null)
    setTurns((list) => [
      ...list,
      {
        key,
        phase: 'sending',
        prompt: text,
        attachments: attachments.map((a) => ({ name: a.name, size: new Blob([a.content]).size })),
        parts: [],
        pending: '',
        tools: [],
        confirmations: [],
        error: null,
        storedBefore: sentMessages(conversation.data?.messages ?? []).length,
      },
    ])
    const body = { text, context, client_turn_id: key, ...(attachments.length > 0 ? { attachments } : {}) }
    const follower = eventFollower(key)
    // Les envois partent un par un : chacun attend que le serveur ait répondu au précédent
    // (tour lancé, mis en attente ou refusé), pour que la file garde l'ordre d'envoi.
    const previous = arrival.current
    let arrived = () => {}
    arrival.current = new Promise<void>((resolve) => {
      arrived = resolve
    })
    let received = true
    try {
      await previous
      try {
        await api.streamCompanionMessage(id, body, follower.onEvent, arrived)
      } catch (error) {
        arrived()
        // Coupure (train, navigateur en veille…) : le tour continue côté serveur
        // (08/12/2026) ; on s'y rebranche dès que le réseau revient, et on rattrape.
        // Ticket 86fb1727 : seuls ces deux cas prouvent que le message n'est pas arrivé
        // (refus nommé avant le tour, ou message inconnu du serveur). Une réponse perdue
        // après acceptation n'en est pas un : rendre la saisie ferait renvoyer en double.
        // Un refus écrit dans la conversation est arrivé, lui : il y reste avec son erreur.
        if (!isLostResponse(error)) {
          if (!storedRefusal(error)) received = false
          throw error
        }
        try {
          await resumeTurn(follower, key, error)
        } catch (resumeError) {
          if (resumeError === error) received = false
          throw resumeError
        }
      }
    } catch (error) {
      if (!storedRefusal(error)) setSendError(error)
      // Réponse perdue (ticket 00e3c301 : page HTML 504 du proxy, coupure avant ou pendant
      // le flux) : le tour a pu aller au bout côté serveur, écriture acceptée comprise.
      // L'écran de gauche relit ses données ; la conversation est relue comme après chaque
      // tour.
      if (isLostResponse(error)) void refreshScreen()
      // Un refus avant le tour peut venir d'un choix devenu inutilisable (connexion
      // supprimée, modèle retiré : ticket 9ab86ed6) : le choix est relu, pour que le volet
      // demande de choisir au lieu de montrer encore l'ancien comme valable.
      else void queryClient.invalidateQueries({ queryKey: ['companion-choice'] })
    } finally {
      arrived()
      await finishTurn(key)
    }
    return received
  }

  /** Page rouverte (ou rechargée) : un message en route est repris depuis le début, sa
   * réponse se reconstruit, puis la conversation stockée la remplace (08/12/2026). Ceux
   * qui attendent leur tour sont repris de même, chacun par son identifiant (ticket
   * b44dd67c). Un message déjà suivi ici ne l'est pas deux fois. */
  const adopt = async (state: CompanionTurnState) => {
    const target = state.client_turn_id ?? ''
    const key = target || newTurnId()
    if (known.current.has(key)) return
    known.current.add(key)
    setTurns((list) => [
      ...list,
      {
        key,
        phase: state.started === false ? 'queued' : 'live',
        prompt: state.text ?? '',
        attachments: state.attachments ?? [],
        parts: [],
        pending: '',
        tools: [],
        confirmations: [],
        error: null,
      },
    ])
    const follower = eventFollower(key)
    try {
      await resumeTurn(follower, target, null)
    } catch {
      // Comme avant : la conversation relue ci-dessous dit où en est l'échange.
    } finally {
      await finishTurn(key)
    }
  }
  const adoptLatest = useRef(adopt)
  useEffect(() => {
    adoptLatest.current = adopt
  })
  const linked = Boolean(companion?.linked)
  useEffect(() => {
    if (!id || !linked) return
    let gone = false
    api
      .getCompanionTurn(id)
      .then((state) => {
        if (gone) return
        // Le tour en cours d'abord, puis les messages en attente, dans l'ordre de la file.
        if (state.state === 'running') void adoptLatest.current(state)
        for (const waiting of state.queue ?? []) {
          if (waiting.client_turn_id) void adoptLatest.current(waiting)
        }
      })
      .catch(() => undefined)
    return () => {
      gone = true
    }
  }, [id, linked])

  const resetMutation = useMutation({
    mutationFn: () => api.clearCompanionConversation(id),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: conversationKey }),
  })
  // Changer de moteur ou de modèle (ticket 9ab86ed6) : le serveur enregistre le choix, vide
  // la conversation de chaque moteur et ferme leurs sessions ; l'écran relit tout.
  const chooseMutation = useMutation({
    mutationFn: (input: CompanionEngineChoiceInput) => api.saveMyCompanionChoice(input),
    onSuccess: async (next) => {
      queryClient.setQueryData(['companion-choice'], next)
      await queryClient.invalidateQueries({ queryKey: ['companion-conversation'] })
    },
  })
  const [engineNotice, setEngineNotice] = useState<EngineNotice | null>(null)
  // Choix imposé par la règle (ticket ecde63ad, décision 5) : enregistré par la route
  // ordinaire, que le serveur revérifie et qui vide la conversation comme tout changement.
  // Le serveur n'enregistre rien à la lecture (une lecture reste sans effet). Une seule
  // tentative par choix imposé (`imposedTried`) : un refus ne boucle pas ; jamais pendant
  // un tour, qu'un changement interromprait.
  const toImpose = imposedToSave(engine)
  const imposeKey = toImpose ? JSON.stringify(toImpose) : ''
  const wasStale = Boolean(engine?.stale)
  const [imposedTried, setImposedTried] = useState('')
  const choose = chooseMutation.mutate
  const running = runningTurns(turns)
  const turnRunning = running.length > 0
  // Échec de cet enregistrement (refus, coupure) : dit dans le volet, avec « Réessayer »,
  // au lieu d'un volet qui demanderait de choisir sans rien proposer.
  const [imposeError, setImposeError] = useState<unknown>(null)
  useEffect(() => {
    if (!toImpose || imposedTried === imposeKey || turnRunning || chooseMutation.isPending) return
    setImposedTried(imposeKey)
    setImposeError(null)
    choose(toImpose, {
      onSuccess: () => setEngineNotice(wasStale ? 'switched' : null),
      onError: (error) => {
        setImposeError(error)
        void queryClient.invalidateQueries({ queryKey: ['companion-choice'] })
      },
    })
  }, [toImpose, imposeKey, imposedTried, turnRunning, chooseMutation.isPending, choose, wasStale, queryClient])

  const tabs: DockTab[] = [...(companion !== null ? (['companion'] as const) : []), ...extraTabs.filter((t) => t !== 'companion')]
  const tab: DockTab = tabs.includes(chosenTab) ? chosenTab : (tabs[0] ?? 'companion')

  const value: CompanionState = {
    companion,
    engine,
    needsChoice,
    chooseEngine: async (input) => {
      await chooseMutation.mutateAsync(input)
      // Nouveau choix après un choix devenu interdit (ticket ecde63ad) : fait sans
      // confirmation, puisque rester n'était pas possible ; le volet dit pourquoi la
      // conversation a été vidée.
      setEngineNotice(wasStale ? 'cleared' : null)
    },
    choosing: chooseMutation.isPending,
    engineNotice,
    dismissEngineNotice: () => setEngineNotice(null),
    imposeError,
    retryImpose: () => {
      setImposeError(null)
      setImposedTried('')
    },
    open: prefs.open && tabs.length > 0,
    width: Math.max(COMPANION_MIN_WIDTH, prefs.width),
    setOpen: (open) => update({ open }),
    tabs,
    tab,
    showTab: (next) => {
      setChosenTab(next)
      update({ open: true })
    },
    setTabAvailable,
    setWidth: (width) => update({ width: Math.max(COMPANION_MIN_WIDTH, Math.round(width)) }),
    messages: conversation.data?.messages ?? [],
    loading: conversation.isLoading,
    turns: shownTurns,
    awaiting: running.some((turn) => turn.confirmations.some((c) => c.accepted === undefined)),
    decide: async (callId, accepted) => {
      await api.decideCompanionWrite(id, callId, accepted)
    },
    sending: turnRunning,
    // L'erreur reste dans `sendError`, affichée par le volet.
    sendError,
    send,
    reset: async () => {
      await resetMutation.mutateAsync()
    },
    resetting: resetMutation.isPending,
    setSelection,
  }
  return <Ctx.Provider value={value}>{children}</Ctx.Provider>
}

export function useCompanion(): CompanionState | null {
  return useContext(Ctx)
}

/** Déclare un onglet du volet droit disponible tant que `available` est vrai et que
 * l'appelant est monté. Sans fournisseur : sans effet. */
export function useDockTab(tab: DockTab, available: boolean): void {
  const setTabAvailable = useContext(Ctx)?.setTabAvailable
  useEffect(() => {
    if (!setTabAvailable) return
    setTabAvailable(tab, available)
    return () => setTabAvailable(tab, false)
  }, [setTabAvailable, tab, available])
}

/** Déclare l'objet que l'écran montre : il accompagne le prochain message envoyé au
 * compagnon (« décris cette propriété » vise ce que la personne regarde). Retiré quand
 * l'écran disparaît. Sans fournisseur (tests d'une page seule) : sans effet. */
export function useCompanionSelection(selection: SelectedObject | null): void {
  const ctx = useContext(Ctx)
  const setSelection = ctx?.setSelection
  const type = selection?.type
  const key = selection?.key
  useEffect(() => {
    if (!setSelection) return
    setSelection(type && key ? { type, key } : null)
    return () => setSelection(null)
  }, [setSelection, type, key])
}
