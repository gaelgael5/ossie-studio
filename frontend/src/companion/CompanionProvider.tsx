import { createContext, type ReactNode, useCallback, useContext, useEffect, useMemo, useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useLocation } from 'react-router-dom'
import { api } from '../apiClient'
import type {
  CompanionAttachment,
  CompanionAttachmentInfo,
  CompanionAvailable,
  CompanionContext,
  CompanionEvent,
  CompanionMessage,
} from '../apiClient'
import { isLostResponse } from '../errors'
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
}

export type SelectedObject = { type: string; key: string }

type CompanionState = {
  companion: CompanionAvailable | null
  open: boolean
  width: number
  setOpen: (open: boolean) => void
  setWidth: (width: number) => void
  messages: CompanionMessage[]
  loading: boolean
  live: LiveReply | null
  /** Une écriture attend la personne : signalée sur le bouton, même volet fermé. */
  awaiting: boolean
  decide: (callId: string, accepted: boolean) => Promise<void>
  sending: boolean
  sendError: unknown
  send: (text: string, attachments?: CompanionAttachment[]) => void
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
export function applyEvent(reply: LiveReply, event: CompanionEvent): LiveReply {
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

export function replyText(reply: { parts: string[]; pending: string }): string {
  return [...reply.parts, ...(reply.pending ? [reply.pending] : [])].join('\n\n')
}

export function CompanionProvider({ email, children }: { email: string; children: ReactNode }) {
  const queryClient = useQueryClient()
  const { pathname } = useLocation()
  const spaceId = useOptionalWorkspace()?.spaceId ?? null
  const [prefs, setPrefs] = useState<Prefs>(() => readPrefs(email))
  const [selection, setSelection] = useState<SelectedObject | null>(null)
  const [live, setLive] = useState<LiveReply | null>(null)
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
  const companion = available.data?.[0] ?? null
  const id = companion?.id ?? ''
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

  const sendMutation = useMutation({
    mutationFn: async ({ text, attachments }: { text: string; attachments: CompanionAttachment[] }) => {
      // L'espace regardé n'est pas dans le chemin : joint pour get_current_page (08/12/2026).
      const context: CompanionContext = {
        screen: pathname,
        ...(selection ? { object: selection } : {}),
        ...(spaceId ? { space_id: spaceId } : {}),
      }
      setLive({
        prompt: text,
        attachments: attachments.map((a) => ({ name: a.name, size: new Blob([a.content]).size })),
        parts: [],
        pending: '',
        tools: [],
        confirmations: [],
        error: null,
      })
      const confirmed = new Set<string>()
      const body = { text, context, ...(attachments.length > 0 ? { attachments } : {}) }
      await api.streamCompanionMessage(id, body, (event) => {
        setLive((reply) => (reply ? applyEvent(reply, event) : reply))
        if (event.type === 'confirmed' && event.success && event.tool_call_id) confirmed.add(event.tool_call_id)
        // Écriture acceptée et faite : l'écran de gauche relit ses données.
        if (event.type === 'tool_end' && event.success && event.tool_call_id && confirmed.has(event.tool_call_id)) {
          void refreshScreen()
        }
      })
    },
    // Réponse perdue (ticket 00e3c301 : page HTML 504 du proxy, coupure avant ou pendant
    // le flux) : le tour a pu aller au bout côté serveur, écriture acceptée comprise. Le
    // message le dit ; l'écran de gauche relit ses données, la conversation stockée est
    // relue ci-dessous comme après chaque tour.
    onError: (error) => {
      if (isLostResponse(error)) void refreshScreen()
    },
    onSettled: async () => {
      // La réponse stockée remplace la réponse en cours, sans trou à l'écran.
      await queryClient.invalidateQueries({ queryKey: conversationKey })
      setLive(null)
    },
  })
  const resetMutation = useMutation({
    mutationFn: () => api.clearCompanionConversation(id),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: conversationKey }),
  })

  const value: CompanionState = {
    companion,
    open: prefs.open && companion !== null,
    width: Math.max(COMPANION_MIN_WIDTH, prefs.width),
    setOpen: (open) => update({ open }),
    setWidth: (width) => update({ width: Math.max(COMPANION_MIN_WIDTH, Math.round(width)) }),
    messages: conversation.data?.messages ?? [],
    loading: conversation.isLoading,
    live,
    awaiting: Boolean(live?.confirmations.some((c) => c.accepted === undefined)),
    decide: async (callId, accepted) => {
      await api.decideCompanionWrite(id, callId, accepted)
    },
    sending: sendMutation.isPending,
    sendError: sendMutation.error,
    send: (text, attachments = []) => sendMutation.mutate({ text, attachments }),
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
