import { ApiRequestError, apiErrorBody } from './errors'
import { baseName, dispositionFilename } from './components/downloadText'
import { mergeViewBeforeWrite, resetDraftViewWhenEmpty, withDraftView } from './draftView'
import type { ClassExtend } from './urbanClass'

// La gouvernance vit dans le dépôt de chaque espace, par branche : les appels
// « /api/governance/… » visent l'espace et la branche choisis dans l'en-tête
// (mémorisés par le contexte d'espace de travail).
const GOVERNANCE = '/api/governance/'

// Espace et branche de CET onglet, posés par le contexte d'espace de travail.
// Pas le stockage local (partagé entre onglets) : un autre onglet qui change de
// branche ne doit pas faire écrire celui-ci dans la mauvaise branche.
let currentWorkspace: { space: string | null; branch: string | null } | null = null

export function setCurrentWorkspace(space: string | null, branch: string | null): void {
  currentWorkspace = { space, branch }
}

function storedWorkspace(): { space: string | null; branch: string | null } {
  if (currentWorkspace) return currentWorkspace
  try {
    return { space: localStorage.getItem('ossie.space'), branch: localStorage.getItem('ossie.branch') }
  } catch {
    return { space: null, branch: null }
  }
}

/** L'espace regardé dans cet onglet (celui de l'en-tête), pour un écran qui n'a pas
 * l'espace en main : les droits d'un espace (ticket 86c29891) se lisent alors sur celui
 * où ses appels « /api/governance/… » écrivent. */
export function currentSpaceId(): string | null {
  return storedWorkspace().space
}

export function governancePath(path: string): string {
  if (!path.startsWith(GOVERNANCE)) return path
  const { space, branch } = storedWorkspace()
  if (!space || !branch) throw new ApiRequestError({ error: 'no_branch_selected' }, 400)
  return `/api/spaces/${space}/branches/${branch}/governance/${path.slice(GOVERNANCE.length)}`
}

// Une réponse qui n'est pas du JSON (page HTML 504 d'un proxy dont le délai est
// dépassé) ou une coupure réseau ne dit pas si l'opération a abouti (ticket 00e3c301 :
// la suppression d'une grosse source finissait côté serveur après le 504). Elles
// deviennent des erreurs nommées, que l'écran traduit au lieu de « (unknown) ».
// Mêmes erreurs pour la réponse lue en flux du volet du compagnon
// (`streamCompanionMessage`), qui ne passe pas par `apiFetch`.

/** Une coupure réseau, avant la réponse ou pendant sa lecture : `server_unreachable`. */
async function reached<T>(read: () => Promise<T>): Promise<T> {
  try {
    return await read()
  } catch (error) {
    if (error instanceof TypeError) throw new ApiRequestError({ error: 'server_unreachable' }, 0)
    throw error
  }
}

async function send(input: string, init?: RequestInit): Promise<Response> {
  return reached(() => fetch(input, init))
}

/** Un texte rendu par le serveur qui n'est pas du JSON : `server_unreadable`, avec le statut. */
function parseJson(text: string, status: number): unknown {
  try {
    return JSON.parse(text)
  } catch {
    throw new ApiRequestError({ error: 'server_unreadable', error_args: { status } }, status)
  }
}

async function readJson(response: Response): Promise<unknown> {
  const text = await reached(() => response.text())
  return text ? parseJson(text, response.status) : {}
}

// Une écriture qui peut changer les droits de la personne connectée (ticket 86c29891) :
// profils, équipes, comptes, rattachement d'une équipe à un espace, droits par personne.
// Les capacités d'un espace (`/me`) et ses droits par genre (`/kind-rights`) sont alors à
// relire. Reconnue ici, au seul point de passage, plutôt que dans chaque page
// d'administration : une page ajoutée plus tard n'aura pas à y penser.
const RIGHTS_WRITE = /^\/api\/(profiles|teams|users)(\/|\?|$)|^\/api\/spaces\/[^/]+\/(teams|rights)(\/|$)/
const rightsListeners = new Set<() => void>()

/** S'abonne aux écritures qui changent des droits ; rend de quoi se désabonner. */
export function onRightsChanged(listener: () => void): () => void {
  rightsListeners.add(listener)
  return () => rightsListeners.delete(listener)
}

function notifyRightsWrite(path: string, method: string | undefined): void {
  if (!method || method.toUpperCase() === 'GET' || !RIGHTS_WRITE.test(path)) return
  rightsListeners.forEach((listener) => listener())
}

async function apiFetch<T>(path: string, init?: RequestInit): Promise<T> {
  // Le chemin développé d'abord (ticket c15d4366) : « /api/governance/… » ne nomme pas la
  // branche, et la bascule en vue « Fusionnée » la lit dans le chemin ; sur le chemin brut,
  // une écriture de gouvernance restait invisible en vue « Publiée ». `no_branch_selected`
  // part donc avant toute bascule.
  const target = governancePath(path)
  mergeViewBeforeWrite(target, init?.method)
  const response = await send(withDraftView(target, init?.method), {
    ...init,
    headers: { 'Content-Type': 'application/json', ...init?.headers },
  })
  if (response.status === 204) {
    notifyRightsWrite(path, init?.method)
    return undefined as T
  }
  const body = await readJson(response)
  // Corps vérifié (ticket c8d91e9d) : un JSON hors du format de l'application devient une
  // erreur nommée au lieu d'un code `undefined`. Même garde aux trois autres lectures d'erreur.
  if (!response.ok) throw new ApiRequestError(apiErrorBody(body, response.status), response.status)
  notifyRightsWrite(path, init?.method)
  return body as T
}

/** Envoi d'un fichier (multipart) : le navigateur pose lui-même l'en-tête et sa
 * frontière, jamais `application/json`. */
async function apiUpload<T>(path: string, form: FormData, method = 'PUT'): Promise<T> {
  const target = governancePath(path) // développé avant la bascule, comme apiFetch (ticket c15d4366)
  mergeViewBeforeWrite(target, method)
  const response = await send(withDraftView(target, method), { method, body: form })
  const body = await readJson(response)
  if (!response.ok) throw new ApiRequestError(apiErrorBody(body, response.status), response.status)
  return body as T
}

/** Un fichier rendu par le serveur (compte rendu CSV…) ; une erreur reste du JSON. */
async function apiDownload(path: string, form: FormData): Promise<Blob> {
  const response = await send(withDraftView(governancePath(path), 'POST'), { method: 'POST', body: form })
  if (!response.ok) throw new ApiRequestError(apiErrorBody(await readJson(response), response.status), response.status)
  return reached(() => response.blob())
}

/** Un fichier rendu par une lecture (GET) : la vue choisie pour la branche s'applique, comme
 * pour `apiFetch` ; une erreur reste du JSON. */
async function apiGetBlob(path: string): Promise<Blob> {
  const response = await send(withDraftView(governancePath(path), 'GET'))
  if (!response.ok) throw new ApiRequestError(apiErrorBody(await readJson(response), response.status), response.status)
  return reached(() => response.blob())
}

/** Un fichier d'une branche téléchargé au clic (ticket E4) : la vue choisie pour la branche
 * est lue à cet instant, comme pour `apiGetBlob`, et le fichier garde le nom que le serveur
 * lui donne. Un lien `<a download>` nu ne passait pas par `withDraftView` : en vue « Publiée »,
 * il rendait le contenu du brouillon. */
async function apiGetFile(path: string): Promise<{ blob: Blob; filename: string }> {
  const response = await send(withDraftView(governancePath(path), 'GET'))
  if (!response.ok) throw new ApiRequestError(apiErrorBody(await readJson(response), response.status), response.status)
  const blob = await reached(() => response.blob())
  const served = dispositionFilename(response.headers.get('Content-Disposition'))
  return { blob, filename: served || baseName(path.split('?')[0] ?? path) }
}

export interface SessionUser {
  email: string
  role: string
}
export interface SessionState {
  bootstrap_required: boolean
  authenticated: boolean
  user: SessionUser | null
  capabilities?: string[]
  /** Capacités gagnées sur au moins un espace par une équipe rattachée. */
  space_capabilities?: string[]
  language?: string
  /** La culture du compte (ticket 27392178) : `fr-FR`, `en-US`… ; « » : aucune. */
  culture?: string
  /** Porte un profil administrateur : ce qui n'est ouvert qu'à eux (journal du compagnon). */
  is_admin?: boolean
}

/** Pseudo-capacité des écrans réservés aux administrateurs, sans droit réglable (journal
 * du compagnon, Gael 08/12/2026) : ajoutée par `sessionCapabilities` quand `is_admin`. */
export const ADMIN_ONLY = '@admin'

/** Capacités qui ouvrent un écran : globales + gagnées sur au moins un espace.
 * Le serveur reste juge espace par espace ; l'écran ne fait que montrer.
 *
 * Réservée au menu, au routage (`gate()` d'App.tsx) et au hub des réglages : ouvrir une page
 * avant de choisir son espace. Ce qu'un écran d'un espace lit ou écrit passe par
 * `useSpaceCapabilities` ; une capacité globale par `globalCapabilities`. */
export function sessionCapabilities(session: SessionState | undefined): string[] {
  return [
    ...(session?.capabilities ?? []),
    ...(session?.space_capabilities ?? []),
    ...(session?.is_admin ? [ADMIN_ONLY] : []),
  ]
}

export interface ProfileItem {
  id: string
  name: string
  slug: string
  description: string
  capabilities: string[]
  /** Les capacités d'écriture d'espace du profil, calculées par le serveur depuis le
   * catalogue : de quoi annoncer qu'un profil global écrit dans tous les espaces. */
  space_writes?: string[]
  /** Droits par genre (ticket e33f145d) : `{clé: [actions]}`, clé `cartographie-objet:application`… */
  kind_rights?: Record<string, string[]>
  is_admin: boolean
  is_default: boolean
  user_count: number
}

/** Un genre réglable par type dans un profil (ticket e33f145d) et ses actions, dans l'ordre. */
export interface KindGenre {
  genre: string
  actions: string[]
  typed: boolean
  /** Action → capacité qui la donne quand le profil ne règle pas la clé. */
  fallback: Record<string, string>
}

/** Une ligne de la grille : une clé réglable (`cartographie-objet:application`). */
export interface KindRow {
  kind: string
  label: string
  /** Les espaces où le type existe (branche publiée). */
  spaces: string[]
  /** Les actions qui ont un geste pour cette ligne (absent : toutes celles du genre). */
  actions?: string[]
  /** Le repli propre à la ligne, quand ce n'est pas celui du genre (ticket 6aee9bd6). */
  fallback?: Record<string, string>
}

/** Les droits par genre de la personne sur un espace :
 * `kinds[clé] ?? type_defaults[clé] ?? defaults[genre]`. */
export interface KindRightsState {
  defaults: Record<string, string[]>
  type_defaults?: Record<string, string[]>
  kinds: Record<string, string[]>
}
export interface CapabilityDomain {
  domain: string
  capabilities: string[]
}

export interface UserItem {
  id: string
  email: string
  display_name: string
  is_oidc: boolean
  last_login_at: string | null
  profile_id: string | null
  profile_name: string | null
  profile_pinned: boolean
  // Compte désactivé par un administrateur (ticket M2) : l'instant, sinon null.
  disabled_at?: string | null
  teams: UserTeam[]
  space_rights: SpaceRight[]
  // Droits tenus en personne sur un espace, hors équipe (ticket b698df8e).
  space_personal_rights?: SpacePersonalRight[]
}

export interface SpaceRight {
  space_id: string
  space_name: string
  profile_name: string
  team_name: string
}

export interface SpacePersonalRight {
  space_id: string
  space_name: string
  right: string
}

/** Un travail de la personne sur une branche (ticket 5f912462) ; `review` : une relecture
 * en cours, arrêtée à la suppression du compte. */
export interface DepartureItem {
  kind: 'draft' | 'shelf' | 'publication' | 'review'
  space_id: string
  space_name: string
  branch_id: string
  branch_label: string
  /** Le successeur a déjà un travail du même genre sur la branche. */
  conflict?: boolean
}

export interface DeparturePerson {
  id: string
  email: string
  display_name: string
}

/** Ce que laisse une personne dont on supprime le compte, montré avant de confirmer. */
export interface UserDeparture {
  user: DeparturePerson
  successor: DeparturePerson | null
  successor_required: boolean
  work: DepartureItem[]
  reviews: DepartureItem[]
  last_admin_spaces: { id: string; name: string }[]
  /** `sources` : les sources publiées de son espace qui citent la connexion ; sans
   * successeur, une seule suffit à l'exiger (`successor_required`). */
  connections: { kind: 'forge' | 'database'; label: string; sources?: number }[]
  /** Avec un successeur, les connexions le suivent au lieu de partir (epic deaa6d1c). */
  connections_follow?: boolean
  secrets: { slug: string; label: string }[]
  successor_hidden_spaces: { id: string; name: string }[]
}

export interface AccountDeletion {
  successor_id: string
  abandon: { kind: DepartureItem['kind']; branch_id: string }[]
}

export interface PersonalCredential {
  id: string
  connection_id: string
  forge: string
  url: string
  status: 'a_saisir' | 'jamais_teste' | 'valide' | 'refuse'
  forge_login: string | null
  error_code: string | null
  checked_at: string | null
}

export interface DraftObjectItem {
  path: string
  state: 'created' | 'modified' | 'deleted'
  changed_upstream: boolean
}

export interface MergeConflict {
  pointer: string
  base: unknown
  theirs: unknown
  mine: unknown
}

export interface MergeView {
  path: string
  state: 'created' | 'modified' | 'deleted'
  changed_upstream: boolean
  readonly: boolean
  /** Objet raw d'une source : lecture seule même en conflit (ticket 173c6ed6). */
  collected?: boolean
  kind: 'none' | 'auto' | 'conflict' | 'text' | 'text_conflict' | 'deleted_upstream' | 'deleted_in_draft'
  structured: boolean
  base: unknown
  theirs: unknown
  mine: unknown
  theirs_absent: boolean
  mine_absent: boolean
  proposed: unknown
  conflicts: MergeConflict[]
  /** Fenêtre graphique (feature fcf32f4a) : marque d'un conflit non tranché. */
  marker: string
  /** Blocs pris d'un seul côté sans décision. */
  auto: number
  /** Fichiers entiers ; `proposed` : le milieu, chaque conflit marqué. */
  texts: { base: string | null; theirs: string | null; mine: string | null; proposed: string | null }
}

export type MergeChoice = 'theirs' | 'mine' | { value: unknown }

export interface ImpactItem {
  path: string
  reads: string[]
  rules: string[]
  verified: boolean
}

/** Un problème d'un fichier de la vue (page de publication, ticket 48618517). Règle
 * d'or : `blocking` dès que `level` vaut `error`, même s'il existait déjà dans la
 * version publiée (`published`). */
export interface PublicationProblem {
  level: 'error' | 'warning'
  rule: string
  message_code: string
  args: Record<string, string>
  blocking: boolean
  published: boolean
}

export type PublicationFilter = 'all' | 'problems' | 'errors' | 'warnings' | 'to_validate' | 'mine'

/** Ce que la page Publier montre d'un fichier à la place de son chemin seul (ticket
 * 7027bd01). `name` : null quand le fichier n'a pas de nom connu ; `kind` : le genre du
 * fichier, traduit par l'écran ; `type_name` : le titre du type d'un objet. */
export interface FileLabel {
  name: string | null
  kind: string | null
  type_name: string | null
}

/** Un fichier de la vue : son document, son état dans le brouillon, son statut de
 * validation et ses problèmes. */
export interface PublicationFile {
  path: string
  document_type: string | null
  identity: Record<string, unknown> | null
  name: string | null
  label?: FileLabel
  draft: 'created' | 'modified' | 'deleted' | null
  status: 'valid' | 'error' | 'warning' | 'to_validate' | 'deleted'
  detected: boolean
  problems: PublicationProblem[]
}

/** La passe de validation de la vue dans la file. */
export interface PublicationQueue {
  state: 'running' | 'pending' | null
  position: number | null
  ahead: number
  done: number
  total: number
}

/** L'état de validation de la vue de la personne, tel que la page de publication et
 * les agents le lisent (`get_validation_log`). */
export interface PublicationState {
  view: 'draft'
  counts: Record<PublicationFilter | 'valid', number>
  errors_outside_draft: number
  comparison: { compared: boolean; disk_files: number | null; index_files: number; detected: number }
  last_pass: { at: string | null; trigger: string | null; error: string | null }
  queue: PublicationQueue
  files: PublicationFile[]
  total: number
  limit: number
}

export interface PublishReadiness {
  ok: boolean
  reasons: string[]
  conflicts: string[]
  validation: { errors: number; errors_outside_draft: number; to_validate: number; queue: PublicationQueue }
  /** La publication en attente de la personne (ticket ee6b9813) et la taille de la file. */
  pending_publication?: PendingPublication | null
  queue?: number
  /** La mise de côté (ticket e1825225) : « Mettre de côté » possible et combien
   *  d'objets il prendrait ; ce qui empêche de rappeler (vide : possible). */
  shelf?: { count: number; updated_at: string } | null
  shelve_allowed?: boolean
  shelvable?: number
  recall_blocked?: string[]
  /** Les sources en attente de publication dont le brouillon dépend (ticket 15183a72) :
   *  déclarées seulement dans le brouillon d'une autre personne ; la publication attend. */
  pending_sources?: string[]
}

/** Une publication de la file d'une base (ticket 64a91c1c). */
export interface QueueItem extends PendingPublication {
  position: number
  author: string
  files: number
  /** Qui la traite en ce moment (bail en cours), sinon null. */
  reviewer: string | null
  processable: boolean
}

export interface ReviewFile {
  path: string
  state: 'created' | 'modified' | 'deleted'
  document_type: string | null
  identity: Record<string, unknown> | null
  corrected: boolean
}

/** Le traitement que la personne tient : la publication chargée dans sa vue. */
export interface ReviewState {
  publication: QueueItem
  started_at: string
  files: ReviewFile[]
  corrections: number
  golden: { ok: boolean; reasons: string[]; conflicts: string[] }
}

export interface PublicationQueueState {
  base: string
  items: QueueItem[]
  review_blocked: string[]
  review: ReviewState | null
}

/** Ce que le rappel de la mise de côté a donné (ticket e1825225). */
export interface RecallResult {
  recalled: string[]
  identical: string[]
  kept_newer: string[]
  changed_upstream: string[]
}

/** Ce que la restauration d'une sauvegarde du brouillon a donné, chemin par chemin. */
export interface RestoreResult {
  restored: string[]
  identical: string[]
  replaced: string[]
  changed_upstream: string[]
}

/** Une publication par branche personnelle (ticket ee6b9813). */
export interface PendingPublication {
  id: string
  branch: string
  target: string
  outcome: 'merged' | 'pr' | 'ready'
  status: 'pending' | 'merged' | 'closed' | 'withdrawn'
  pr_id: string | null
  pr_url: string | null
  comment: string
  commit: string
  created_at: string
}

export interface PublishResult {
  commit: string
  published: number
  outcome: 'merged' | 'pr' | 'ready'
  branch: string
  pull_request: { id: string; number: number; url: string; state: string } | null
  publication: PendingPublication
  merge_refused: string | null
  /** Fiches des producteurs de contenu jointes au lot (epic bc81f597, ticket cae6084d) :
   * écrites ou supprimées par rapport à la branche, et nombre de fiches calculées. */
  fiches?: { written: string[]; removed: string[]; computed: number }
}

/** Le contrôle des fiches d'un gabarit sur la branche publiée (ticket 79eb7c44). */
export interface CartoFichesCount {
  type: string
  gabarit: string
  a_jour: number
  differentes: number
  manquantes: number
  en_trop: number
}

export interface CartoFichesCheck {
  gabarits: CartoFichesCount[]
  total: Omit<CartoFichesCount, 'type' | 'gabarit'>
}

/** L'avancement de la publication en cours (ticket cae6084d) : `step` null hors publication. */
export interface PublishProgress {
  step: 'fiches' | null
  done: number
  total: number
}

export interface DraftSummary {
  count: number
  revision: number
  changed_upstream_count: number
  objects: DraftObjectItem[]
  /** Commentaire du commit de la prochaine publication (page ou agent). */
  commit_message: string
  limits: { commit_message: number }
}

export interface SpaceTeam {
  team_id: string
  team_name: string
  profile_id: string
  profile_name: string
}

// `name` : valeur du claim OIDC, identité de l'équipe (porte ses droits) ; `label` :
// ce qu'on affiche, seul modifiable pour une équipe liée au claim (décision de Gael,
// ticket 9b3c392d). Facultatif : un serveur plus ancien ne le rend pas.
export interface UserTeam {
  id: string
  name: string
  label?: string
  origin: string
}

export interface TeamItem {
  id: string
  name: string
  label?: string
  slug: string
  origin: string
  profile_id?: string | null
  profile_name?: string | null
}

export interface RoleMapping {
  id: string
  role_value: string
  profile_id: string
  profile_name: string | null
}
export interface ConnectorTeam {
  id: string
  name: string
  label?: string
  slug: string
}
export interface OidcConnectorItem {
  id: string
  label: string
  slug: string
  issuer: string
  accounts: number
  client_secret_slug: string
  roles_claim: string
  mappings: RoleMapping[]
  team_claim: string
  teams: ConnectorTeam[]
  // Orientation à la connexion : domaines sans « @ », phrase (vide = défaut).
  email_domains: string[]
  login_prompt: string
}

// Connecteur tel que l'écran de connexion le voit : jamais de secret.
export interface LoginConnector {
  id: string
  label: string
  prompt: string
}

export interface Connection {
  id: string
  label: string
  slug: string
  forge: string
  url: string
  identity: string
  last_status: string
  last_error_code: string | null
  last_checked_at: string | null
  secret_slug: string
  secret_label: string
  secret_used_by_others: number
  /** La case « supprimer aussi le secret » aura un effet : secret de l'appelant, ou sans
   * propriétaire avec `secrets:write` (ticket 0c59c37d). */
  secret_deletable?: boolean
  /** Connexions par personne (08/12/2026) : à moi, ou à l'application (sans propriétaire).
   * Une connexion personnelle ne se partage pas (ticket d6c0e8f2) : ce qui se partage, ce
   * sont les connexions d'un espace. Qui la voit la gère. */
  owner?: ConnectionOwner
  /** Ticket 88bc0595 : l'espace où la connexion personnelle a été déclarée ; une
   * connexion d'avant n'en a pas encore (`needs_space`). */
  space_id?: string | null
  space_name?: string
  needs_space?: boolean
  /** Connexion d'une autre personne, que voit l'administrateur global. */
  owner_id?: string
  owner_label?: string
}

export type ConnectionOwner = 'me' | 'person' | 'application'

/** Un espace où déclarer une connexion personnelle. */
export interface ConnectionSpace {
  id: string
  name: string
}

export interface ForgeSpec {
  forge: string
  default_url: string
  url_required: boolean
  secret_category: string
  /** GitLab : un jeton de flux, second secret d'une connexion d'espace (ticket fd8c350e). */
  needs_feed_token?: boolean
}

export interface DbConnectionItem {
  id: string
  label: string
  slug: string
  engine: string
  target: string
  identity: string
  server_version: string
  last_status: string
  last_error_code: string | null
  last_checked_at: string | null
  secret_slug: string
  secret_label: string
  secret_used_by_others: number
  /** La case « supprimer aussi le secret » aura un effet : secret de l'appelant, ou sans
   * propriétaire avec `secrets:write` (ticket 0c59c37d). */
  secret_deletable?: boolean
  /** Salesforce : mode (`client_credentials` | `user`), org et version d'API. Vide pour
   * les autres moteurs. */
  details?: Record<string, string>
  /** Connexions par personne (08/12/2026) : à moi, ou à l'application (sans propriétaire).
   * Qui la voit la gère. */
  owner?: ConnectionOwner
  /** Ticket 88bc0595 : comme pour une forge. */
  space_id?: string | null
  space_name?: string
  needs_space?: boolean
  owner_id?: string
  owner_label?: string
}

export interface DbEngineField {
  name: string
  kind: string
  default: string
  required: boolean
  options: string[]
}

export interface DbtEnvironment {
  id: string
  name: string
  project_id: string
  project_name: string
  deployment_type: string
}

export interface DbEngineSpec {
  engine: string
  secret_category: string
  secret_kind: string
  target_field: string
  fields: DbEngineField[]
}

/** Connexion de forge d'un espace (ticket bafcd5de) : elle appartient à l'espace et ne
 * sert que dans lui. Jamais rien de son secret. */
export interface SpaceForgeConnection {
  id: string
  label: string
  slug: string
  forge: string
  url: string
  identity: string
  last_status: string
  last_error_code: string | null
  last_checked_at: string | null
  /** Sources publiées de l'espace qui la citent. */
  used_by_sources: number
  /** La connexion du dépôt de l'espace (ticket fd8c350e) : ni supprimable, ni déplaçable
   * hors de la forge du dépôt. */
  is_repo: boolean
  /** GitLab : la surveillance lit le flux Atom avec un jeton de flux, second secret de la
   * connexion, posé par qui gère les connexions de l'espace. */
  needs_feed_token: boolean
  has_feed_token: boolean
}

/** Connexion de base d'un espace (ticket bafcd5de). `params` : les paramètres en clair,
 * pour le formulaire de modification, rendus à qui gère les connexions de l'espace
 * seulement (vide sinon). */
export interface SpaceDbConnection {
  id: string
  label: string
  slug: string
  engine: string
  target: string
  identity: string
  server_version: string
  last_status: string
  last_error_code: string | null
  last_checked_at: string | null
  details: Record<string, string>
  params: Record<string, string>
  used_by_sources: number
}

/** Le mode d'authentification d'une connexion d'API (ticket 06e4a2f2). */
export type ApiAuthMode = 'none' | 'bearer' | 'basic' | 'apikey' | 'oauth2'

/** Connexion d'API d'un espace (ticket 06e4a2f2) : l'adresse de base, l'authentification
 * et le secret que citent les imports par API de l'espace. `auth` : les réglages non
 * secrets du mode (nom et emplacement d'une clé d'API ; adresse du jeton, portée, audience
 * et envoi de l'identifiant d'un client OAuth2) ; le secret ne se relit jamais. */
export interface SpaceApiConnection {
  id: string
  label: string
  slug: string
  base_url: string
  auth_mode: ApiAuthMode
  auth: Record<string, unknown>
  has_secret: boolean
  last_status: string
  last_error_code: string | null
  last_checked_at: string | null
  /** Imports publiés de l'espace qui la citent. */
  used_by_imports: number
}

/** Ce qui se saisit d'une connexion d'API : `identifier` (Basic : l'identifiant ; OAuth2 :
 * l'identifiant du client) et `secret` (jeton, mot de passe, clé, secret du client). À la
 * modification, un secret vide garde l'actuel. */
export interface SpaceApiInput {
  label: string
  base_url: string
  auth_mode: ApiAuthMode
  auth: Record<string, unknown> | null
  identifier: string
  secret: string
}

export interface SpaceConnections {
  /** La personne gère les connexions de l'espace (`spaces:admin` sur lui). */
  can_manage: boolean
  forges: SpaceForgeConnection[]
  databases: SpaceDbConnection[]
  apis: SpaceApiConnection[]
  /** Les connexions personnelles de la personne déclarées dans l'espace : elle seule les
   * choisit dans une source (ticket 7ed258bb). */
  personal?: { forges: SpacePersonalConnection[]; databases: SpacePersonalConnection[] }
}

/** Une connexion personnelle de la personne, proposée dans le formulaire d'une source. */
export interface SpacePersonalConnection {
  id: string
  label: string
  slug: string
  identity: string
  last_status: string
  personal: true
  forge?: string
  engine?: string
}

/** Le secret saisi en valeur : vide à la modification, l'actuel est gardé. `key_file`
 * (base64) et `passphrase` : moteurs à fichier de clé privée (Snowflake). */
export interface SpaceSecretInput {
  secret: string
  key_file?: string
  passphrase?: string
}

export const FORGE_DEFAULT_URL: Record<string, string> = {
  github: 'https://github.com',
  gitlab: 'https://gitlab.com',
  azure_devops: '',
}

export interface GitSpace {
  id: string
  name: string
  slug: string
  connection_id: string
  /** Le libellé de sa connexion de dépôt, une connexion de l'espace (ticket fd8c350e). */
  connection_label: string | null
  repo_url: string
  last_probe_status: string | null
  last_probe_at: string | null
  /** Surveillance de la branche de base (ticket ccb505f1) ; null : pas de flux. */
  watch?: WatchBadge | null
  /** Droits de la personne sur cet espace, tenus par personne (ticket 19a24032) :
   * `spaces:admin`, `spaces:delete`. « Supprimer » n'est montré qu'avec le second. */
  my_rights?: string[]
  /** Le style de couleur de l'espace ; null : les couleurs d'Ossie. */
  color_style?: ColorStyle | null
}

/** Un style de couleur (Gael, 28/12/2026), en `#rrggbb` : la barre du haut, son repère (le
 * trait de l'entrée ouverte, le logo), les boutons et les liens. */
export interface ColorStyle {
  id: string
  name: string
  bar: string
  accent: string
  button: string
}
export type ColorStyleBody = Omit<ColorStyle, 'id'>
/** Dans les réglages : avec les espaces qui le portent. Ceux que la personne ne voit pas
 * sont comptés, pas nommés. */
export interface ManagedColorStyle extends ColorStyle {
  spaces: string[]
  hidden_spaces: number
}
/** Les styles proposés à un espace, et le sien (null : les couleurs d'Ossie). */
export interface SpaceColorStyle {
  styles: ColorStyle[]
  style_id: string | null
}

// Une branche de publication abandonnée sur la forge (ticket 66f3d824).
export type AbandonedBranchCase = 'settled' | 'author_gone' | 'unknown'
export interface AbandonedBranch {
  branch: string
  case: AbandonedBranchCase
  committed_at: string | null
  creator: string | null
  creator_source: 'ossie' | 'forge'
  branch_url: string | null
  pr_url: string | null
  publication_status: string | null
}

/** Une personne qui tient un droit sur un espace (ticket 19a24032). */
export interface SpaceUserRight {
  user_id: string
  email: string
  display_name: string
  rights: string[]
}

export interface SourceConnectionRef {
  slug: string
  label?: string
  kind: string
  forge?: string
  engine?: string
  /** Une connexion personnelle (ticket 7ed258bb), avec son propriétaire. */
  personal?: boolean
  owner_id?: string
  owner_label?: string
}
export interface SourceItem {
  slug: string
  ok: boolean
  label?: string
  type?: string
  connection?: SourceConnectionRef
  parameters?: Record<string, unknown>
  error?: string
  /** Nombre de règles de tri de la source (manifeste). */
  triage_count?: number
  /** Niveau de classification de la source, dérivé de ses assets (ticket 5e8680d7). */
  classification?: { scheme: string; values: string[] }[]
  /** Surveillance de la branche de la source (ticket ccb505f1) ; null : pas de flux. */
  watch?: WatchBadge | null
  /** Source Git : les parseurs en vigueur, profil de parsing résolu ; null : tous
   * (manifeste sans liste) ; vide : profil supprimé. */
  parsers?: string[] | null
  /** Règle de nommage des contrats exposés (ticket 02db8d37), ou référence d'un préréglage
   * (ticket 369cfbd2) ; null : pas de règle. */
  contract_naming?: ContractNamingSection | null
  /** La source référence un préréglage qui n'existe plus : proposition actuelle. */
  naming_preset_missing?: boolean
  /** Propriétaire de la source (ticket 83d5fc46) : `type/CLÉ` d'un objet de la cartographie ; null : aucun. */
  owner?: string | null
  /** Le propriétaire en place a disparu (`unknown`) ou n'est plus d'un type associable
   * (`type_not_allowed`) : signalé, jamais retiré. Absent sans lecture de la cartographie. */
  owner_problem?: 'unknown' | 'type_not_allowed' | null
  /** Domaine des contrats exposés depuis la source (slug), présélectionné à l'exposition ; null : aucun. */
  contract_domain?: string | null
  /** Ce qui empêche la source de servir (code d'erreur de la collecte) ; null : rien. */
  connection_problem?: string | null
  /** Elle cite la connexion personnelle d'une autre personne : lecture seule (ticket 7ed258bb). */
  edit_locked?: boolean
}

/** Règle de nommage des contrats d'une source : gabarit à variables et mots retirés. */
export interface ContractNaming {
  /** Absent ou vide (ticket d24ccd99) : la proposition actuelle, sans les mots à retirer. */
  template?: string
  remove_words?: string[]
  /** Gabarit de la clé (ticket 9b83d39f) ; absent : la clé est tirée du nom. */
  key_template?: string
}

/** Référence d'un préréglage de nommage, exclusive d'une règle propre (ticket 369cfbd2). */
export interface ContractNamingPresetRef {
  preset: string
}

/** La section `contract_naming` d'un manifeste : règle propre ou préréglage. */
export type ContractNamingSection = ContractNaming | ContractNamingPresetRef

/** Un préréglage de nommage de l'espace (`sources/<slug>.naming.yaml`). */
export interface NamingPreset {
  slug: string
  path: string
  label: string
  template: string
  remove_words?: string[]
  key_template?: string
  /** Motifs d'un fichier illisible (le préréglage ne nomme alors rien). */
  errors: string[]
  /** Les sources qui le référencent. */
  used_by: string[]
}

export interface NamingPresetInput {
  label: string
  template: string
  remove_words: string[]
  key_template?: string
}

/** Aperçu de la règle sur les contrats déjà collectés de la source. */
export interface ContractNamingPreview {
  contracts: {
    path: string
    exposure_path: string
    title: string
    origin: 'code' | 'found'
    name: string
    key: string
    /** Faux : la règle ne donne rien, la proposition d'avant est gardée. */
    by_rule: boolean
    /** Une autre ligne a la même clé : les deux fichiers iraient dans le même contrat. */
    duplicate: boolean
  }[]
  duplicates: number
  /** Le préréglage demandé n'existe pas (ou plus) : l'aperçu est la proposition actuelle. */
  preset_missing?: boolean
}

/** Un profil de parsing : des parseurs de code regroupés sous un nom (Gael, 08/12/2026). */
export interface ParsingProfile {
  slug: string
  label: string
  parsers: string[]
}

/** Ce que les listes montrent d'un flux de surveillance : le badge « À mettre à jour ». */
export interface WatchBadge {
  enabled: boolean
  outdated: boolean
  /** Commits de retard ; absent ou null : « en retard », sans nombre (Azure DevOps). */
  behind_by?: number | null
  status: 'never_checked' | 'ok' | 'error'
  error_code: string | null
}

/** Le bloc « Surveillance » d'une source ou d'un espace (ticket ccb505f1). */
export interface BranchWatch {
  forge: string
  enabled: boolean
  interval_minutes: number
  min_interval_minutes: number
  default_interval_minutes: number
  /** GitLab : la vérification lit le flux Atom avec le jeton de flux de la connexion
   * d'espace lue (ticket fd8c350e) ; le flux n'en choisit aucun. */
  needs_feed_token: boolean
  /** Ce jeton est posé sur la connexion (jamais sa valeur). */
  feed_token_ready: boolean
  /** Le libellé de la connexion d'espace lue ; null si elle est introuvable. */
  connection_label: string | null
  repository: string
  branch: string
  status: 'never_checked' | 'ok' | 'error'
  error_code: string | null
  last_checked_at: string | null
  next_check_at: string | null
  known_commit: string | null
  remote_commit: string | null
  behind_by: number | null
  outdated: boolean
  can_edit: boolean
}

export interface BranchWatchInput {
  enabled: boolean
  interval_minutes: number
}

/** Un flux à mettre à jour, pour l'indicateur global de l'en-tête. */
export interface OutdatedWatch {
  kind: 'source' | 'space'
  space_id: string
  space_name: string
  source_slug: string
  label: string
  repository: string
  branch: string
  behind_by: number | null
  last_checked_at: string | null
}
export interface SourceInput {
  slug: string
  label: string
  type: string
  connection: string
  parameters: Record<string, unknown>
  /** Absente à la modification : la règle en place est gardée ; gabarit vide : retirée. */
  contract_naming?: ContractNamingSection
  /** Propriétaire (`type/CLÉ`) ; absent à la modification : gardé ; vide : retiré. */
  owner?: string
  /** Domaine des contrats exposés (slug) ; absent à la modification : gardé ; vide : retiré. */
  contract_domain?: string
}

export interface CollectJobStatus {
  /** `stopped` : arrêtée à la demande de la personne, rien d'inscrit (ticket 3abe7ca7). */
  state: 'idle' | 'running' | 'done' | 'failed' | 'stopped'
  started_at?: string
  finished_at?: string | null
  report?: CollectReport | null
  error?: { error: string; error_args: Record<string, unknown>; status: number } | null
  progress?: CollectProgressInfo
}

export interface CollectProgressInfo {
  step: string
  done: string[]
  scanned: number
  total: number
  processed: number
  current: string
}

export interface CollectReport {
  source_commit: string
  added: number
  modified: number
  deleted: number
  unchanged: number
  read: number
  retained: number
  duration_ms: number
  /** `cause` : code stable traduit par l'interface ; `detail` : précision technique. */
  errors: { source: string; cause: string; detail?: string }[]
  /** Avertissements qui n'empêchent pas la lecture du fichier (import externe non
   * suivi, type introuvable…), même forme que les erreurs (ticket e98c93a1). */
  notes?: { source: string; cause: string; detail?: string }[]
  /** Org Salesforce (ticket 8ee7db0e) : usage de l'API par cette collecte. */
  api_usage?: CollectApiUsage | null
}
/** Appels d'API consommés par la collecte d'une org Salesforce, et quota quotidien
 * de l'org à la dernière réponse (`null` si l'org ne l'a pas communiqué).
 * `stopped` : la collecte s'est arrêtée avant la fin — pour ménager le quota, ou
 * (`refused`) parce que Salesforce a refusé un appel ; `pending` objets attendent la
 * collecte suivante. */
export interface CollectApiUsage {
  calls: number
  used: number | null
  limit: number | null
  remaining: number | null
  reserve_percent: number
  stopped: boolean
  refused?: boolean
  pending: number
}

export interface PluginParamItem {
  slug: string
  label: string
  doc: string
  type: string
  default: string
  value: string
}
// Paramètres généraux de l'application, page « Paramètres » (ticket ae8fc4b6).
export interface AppSetting {
  key: string
  value: number
  default: number
  minimum: number
  maximum: number
  source: 'page' | 'config'
  updated_at: string | null
  updated_by: string | null
  /** L'unité de la valeur rangée : octets (saisie en Ko) ou minutes. */
  unit?: 'bytes' | 'minutes' | 'days' | 'switch'
}

export interface ParsingPlugin {
  id: string
  label: string
  version: string
  cible: string
  globs: string[]
  parametres: PluginParamItem[]
}
export interface ScanFileItem {
  path: string
  crc: string
  cible: string
  statut: string
  message: string
  scanned_at: string
}

// --- Explorateur raw (lecture seule de la couche raw) ---
export type RawExplorerMode = 'origin' | 'kind' | 'parser'
export type RawBadge = 'retained' | 'new' | 'modified' | 'excluded' | 'error'

export interface RawCollectState {
  date: string
  files: number
  errors: number
}

export interface RawExplorerSource {
  slug: string
  label: string
  type: string
  collected: boolean
  objects: number
  documents: number
  last_collect: RawCollectState | null
  /**
   * Faux pour une source que seule la base connaît : collectée dans l'espace, déclarée
   * dans le brouillon d'un autre (ticket 490a4b3c). Absent de la réponse d'un arbre.
   */
  declared?: boolean
  /** Auteur de la dernière collecte (pour la marque « pas encore publiée »). */
  collected_by?: string
  /**
   * Non déclarée mais en attente de publication (ticket 15183a72) : créée dans le
   * brouillon d'une autre personne sur la branche. Elle se cure ; la publication attend.
   */
  pending?: boolean
}

export interface RawFolderItem {
  path: string
  /** Éléments directs : sous-dossiers + objets + documents. */
  items: number
  /** Fichiers (objets + documents) du sous-arbre. */
  files: number
}

export interface RawExplorerTree extends RawExplorerSource {
  mode: RawExplorerMode
  folders: RawFolderItem[]
  /** Objets module (cartographie applicative), rangés sous leur dossier. */
  modules?: RawTreeModule[]
}

export interface RawTreeModule {
  file: string
  title: string
  folder: string
}

/** Un module de la vue « Application » (ticket 0fa620be). */
/** Ancre d'un lien de la vue « Application » : calculée (`auto`) ou choisie. */
export type RawAnchor = 'auto' | { side: 'top' | 'right' | 'bottom' | 'left'; at: number }
export interface RawLinkAnchors {
  from: RawAnchor
  to: RawAnchor
}

export interface RawAppModule {
  id: string
  file: string
  title: string
  language: string
  nature: string
  targets: string[]
  project: string
  folder: string
  dependencies: { id: string | null; project: string; title?: string | null }[]
  dependents: string[]
  /** linked : points d'entrée reliés à une opération d'un contrat de la source. */
  counts: { classes: number; entry_points: number; http: number; methods: number; functions: number; linked?: number }
  /** Ancres choisies des liens partant du module (fichier `.view`), par module d'arrivée. */
  anchors?: Record<string, RawLinkAnchors>
  /** Ses contrats OpenAPI reconstruits depuis le code, à la racine de raw (ticket 4896fcb6) :
   * un par contrôleur depuis le ticket 15b74980, titré de la classe (l'ancien contrat du
   * module, titré du module, pour une source collectée avant). Vide ou absent : aucun (pas
   * de route HTTP, ou source collectée avant a3be8bb0). */
  code_contracts?: { path: string; title: string }[]
}

export interface RawApplication {
  modules: RawAppModule[]
  /** linked : opérations du contrat reliées à un point d'entrée du code. */
  contracts: { path: string; title: string; operations: number; linked?: number }[]
}

export interface RawEntryPoint {
  kind: 'http' | 'task' | 'message'
  verb: string | null
  route: string | null
  method: string | null
  owner: string | null
  owner_file?: string
  /** null : pas encore comparé au contrat de la source. */
  contract: { status: 'linked' | 'absent'; operations: { file: string; operationId?: string; verb: string; path: string }[] } | null
}

export interface RawModuleDetail extends Omit<RawAppModule, 'dependents'> {
  dependents: { id: string; title: string }[]
  entry_points: RawEntryPoint[]
  /** Fonctions propres du module (minimal API, procédures et fonctions SQL…). */
  functions?: { name: string; signature: string; entry: boolean }[]
  classes: { title: string; file: string; methods: { name: string; signature: string; entry: boolean }[] }[]
}

/** Tag gouverné posé par une règle de tags, avec sa provenance. */
export interface RawObjectTag {
  tag: string
  rule: string
  rule_name: string
  /** Condition reconnue (inherits | annotation | name | path | field) ; vide si hérité. */
  reason: string
  value: string
  /** « source/fichier » de la classe dont le tag est hérité ; vide sinon. */
  via: string
  via_title: string
}

export interface RawObjectItem {
  file: string
  title: string
  kind: string
  fields: number
  origin: string
  parser: string
  badges: RawBadge[]
  excluded_by: string
  /** public | internal | protected | private | unknown ; vide pour SQL et contrats. */
  visibility: string
  visibility_source: string
  tags: RawObjectTag[]
  /** Nombre d'objets de l'espace qui référencent celui-ci (compteur des vignettes). */
  referenced_by?: number
  /** Espace de noms d'origine (x-namespace) ; vide pour une table, un contrat. */
  namespace?: string
  /** Source de l'objet : posée seulement sur un résultat de recherche (plusieurs sources). */
  source?: string
}

export interface RawDocumentItem {
  path: string
  title: string
  sections: number
}

/** Copie intégrale d'un contrat OpenAPI (ticket e79d008f), sous `raw/contracts/`. */
export interface RawContractItem {
  path: string
  source: string
  title: string
  version: string
  /** null : contrat reconstruit depuis le code, compté seulement à son ouverture (ticket 4896fcb6). */
  operations: number | null
  /** openapi | graphql | wsdl | avro : le format de la copie (tickets 072448de, a4aa2865). */
  format: ContratFormat
  /** Recherche seulement : la source qui le porte (`source` est le contrat d'origine). */
  in_source?: string
  /** « code » : contrat OpenAPI reconstruit depuis le code (ticket 4896fcb6) ; `module` est
   * alors le fichier schéma de son module (vide hors module), `module_title` son titre.
   * Un contrat par contrôleur depuis le ticket 15b74980 : `scope` dit de quoi il est
   * reconstruit, `title` nomme la classe (ou le fichier des fonctions libres) et `source`
   * est son fichier d'origine ; « module » : contrat d'une collecte d'avant, `source` est
   * le fichier de projet du module. */
  origin?: string
  module?: string
  module_title?: string
  scope?: 'class' | 'file' | 'module' | ''
}

/** Ce que transporte un schéma, mis en mots par l'écran. */
export type RawContractSchema =
  | { kind: 'ref'; name: string; file: string }
  | { kind: 'list'; of: RawContractSchema }
  | { kind: 'object'; fields: string[] }
  | { kind: 'oneOf' | 'anyOf' | 'allOf'; options: RawContractSchema[] }
  | { kind: 'type'; type: string; format?: string; enum?: string[] }

export interface RawContractContent {
  media?: string
  schema?: RawContractSchema | null
  /** Objet décrit en ligne : sa clé dans `schemas` (« ~body:0 ») et sa cardinalité. */
  inline?: { key: string; card: string } | null
}

export interface RawContractOperation {
  method: string
  path: string
  summary: string
  description: string
  operation_id: string
  tags: string[]
  deprecated: boolean
  /** Contrat reconstruit depuis le code (ticket 59235e4e) : l'attribut de route maison
   * qui a placé l'opération, tel qu'écrit, et la description de sa classe ; absent
   * ailleurs. `inferred` : retenu sur son seul nom, sa classe n'étant pas dans la source. */
  route_attribute?: { name: string; description: string; inferred: boolean }
  parameters: {
    name: string
    in: string
    required: boolean
    description: string
    schema: RawContractSchema | null
  }[]
  body: (RawContractContent & { required: boolean; description: string }) | null
  responses: (RawContractContent & { code: string; description: string })[]
}

/** Un objet du contrat (ticket 82686dc0) : panneau des propriétés, graphe. */
export interface RawContractObject {
  name: string
  file: string
  description: string
  shape: RawContractSchema
  extends: string[]
  properties: { name: string; required: boolean; description: string; schema: RawContractSchema }[]
  /** Décrit sur place : corps ou réponse d'une action (ticket c62f94e9), liste
   * ou objet dans une propriété (ticket 21566af3). */
  inline?: 'body' | 'response' | 'list' | 'object'
  code?: string
  /** Nom affiché d'une liste ou d'un objet décrits sur place (propriété, « item »). */
  title?: string
  /** Énumération : tous ses choix (la forme `shape` s'arrête à douze), avec la valeur
   * et la description écrites dans le code quand elles existent. */
  choices?: RawContractChoice[]
}

/** Un choix d'une énumération. */
export interface RawContractChoice {
  name: string
  value?: string | number
  description?: string
}

export interface RawContractDetail extends RawContractItem {
  yaml: string
  /** null : la copie n'est plus un contrat lisible (le YAML reste montré). */
  readable: {
    openapi: string
    title: string
    version: string
    description: string
    servers: string[]
    operations: RawContractOperation[]
    objects: { name: string; file: string }[]
    schemas: Record<string, RawContractObject>
  } | null
}

/** Plugin installé, vu depuis un espace (ticket a30b4bd8). */
export interface SpacePluginItem {
  id: string
  label: string
  version: string
  /** « native » ; les plugins importés viendront avec leur cadrage. */
  origin: string
}

export interface SpacePlugins {
  sources: number
  used: (SpacePluginItem & { sources: { slug: string; label: string }[] })[]
  unused: SpacePluginItem[]
}

/** Participant d'un diagramme de séquence (ticket ee2949c2). */
export interface RawDiagramParticipant {
  id: string
  label: string
  type: string
}

/** Diagramme PlantUML ou Mermaid collecté (ticket ee2949c2) : sa copie sous
 * `raw/diagrams/<fichier>/<n>.<puml|mmd>`, son fichier d'origine et son rang. */
export interface RawDiagramItem {
  path: string
  origin: string
  block: number
  format: 'plantuml' | 'mermaid'
  /** sequence | flowchart | class | state | component | mindmap… ; other sinon. */
  kind: string
  title: string
  elements: string[]
  participants: RawDiagramParticipant[]
  /** Cause d'un diagramme mal formé (diagram_unclosed, syntax…) ; vide sinon. */
  error: string
  error_detail: string
}

/** Un diagramme et son texte intégral. Un diagramme PlantUML porte aussi ses fichiers
 * inclus collectés (chemin dans la source → texte) et ceux qui manquent (ticket eb301079). */
export interface RawDiagramDetail extends RawDiagramItem {
  text: string
  includes?: { path: string; text: string }[]
  missing_includes?: string[]
}

/** Un diagramme trouvé dans l'index des documents (`/raw-explorer/diagrams`). */
export interface IndexedRawDiagram {
  source: string
  path: string
  origin: string
  block: number
  format: 'plantuml' | 'mermaid'
  kind: string
  title: string
  elements: string[]
  /** Libellés des participants d'une séquence. */
  participants: string[]
  error: string
}

export interface RawFolderContent {
  path: string
  folders: RawFolderItem[]
  objects: RawObjectItem[]
  documents: RawDocumentItem[]
  contracts?: RawContractItem[]
  diagrams?: RawDiagramItem[]
}

export interface RawTarget {
  slug: string
  file: string
  title: string
  folder: string
}

export interface RawFieldType {
  label: string
  target?: RawTarget | null
  external?: boolean
}

export interface RawReference {
  field: string
  kind: 'field' | 'list' | 'map' | 'foreign_key' | 'depends_on' | 'inherits'
  label: string
  target?: RawTarget | null
  external?: boolean
  cardinality?: string
  /** Relation virtuelle (b5f333b4) : nom du profil qui l'a posée. */
  virtual?: string
}

export interface RawIncoming {
  field: string
  kind: RawReference['kind']
  cardinality: string
  target: RawTarget
  virtual?: string
}

export interface RawHistoryChange {
  code:
    | 'created'
    | 'deleted'
    | 'description_changed'
    | 'field_added'
    | 'field_removed'
    | 'field_type'
    | 'field_required'
    | 'field_description'
  field?: string
  before?: string
  after?: string
  required?: boolean
}

/** Onglet « Changements » : ce que la dernière collecte a changé dans un objet, par
 * rapport à la collecte d'avant (raw en base, ticket e9016242). */
export interface RawObjectChanges {
  file: string
  state: 'new' | 'modified' | 'unchanged'
  /** Date de la dernière collecte de la source (ISO). */
  collected_at: string
  changes: RawHistoryChange[]
}

/** Membre d'une énumération collecté par un parseur de code (ticket a972e813).
 * `value` absente : le code n'en écrit pas (jamais déduite). */
export interface EnumMember {
  name: string
  value?: string | number | boolean | null
  description?: string
}

export interface RawObjectDetail {
  file: string
  title: string
  qualified_name: string
  /** Espace de noms d'origine (namespace, paquet, module) ; vide si inconnu. */
  namespace: string
  kind: string
  badges: RawBadge[]
  excluded_by: string
  visibility: string
  visibility_source: string
  tags: (RawObjectTag & { via_target: RawTarget | null })[]
  /** Tags qu'une règle poserait mais que l'utilisateur a retirés de cet objet. */
  removed_tags: RawObjectTag[]
  /** Classifications retirées des champs (ticket 77ce0d79). */
  removed_classes?: ClassificationRemoval[]
  /** Par tag : classes dérivées qui le perdront aussi si on le retire ici. */
  tag_dependents: Record<string, number>
  description: string
  enum: string[]
  /** Membres détaillés ; vide pour un objet collecté avant le ticket a972e813. */
  enum_members?: EnumMember[]
  fields: {
    name: string
    type: RawFieldType
    required: boolean
    description: string
    annotations: string[]
    visibility: string
    visibility_source: string
    /** Retenu dans l'asset (aujourd'hui) ; plus tard : exposé dans le dataset. */
    exposed: boolean
    /** Classifications posées par les règles de classification (ticket cfc33d51). */
    classification?: FieldClassification[]
  }[]
  exposure: { retained: boolean; exposed: number; hidden: number; missing: string[] }
  references: RawReference[]
  incoming?: RawIncoming[]
  annotations: string[]
  origin: {
    file: string
    line: number | null
    checksum: string
    parser: string
    branch: string
    raw_path: string
  }
  documents: { path: string; title: string }[]
  json: string
  forge_url: string | null
}

export interface RawDocumentDetail {
  path: string
  title: string
  sections: number
  mentions: string[]
  objects: RawTarget[]
}

export interface RawGraphNode {
  id: string
  slug: string
  file: string
  title: string
  kind: string
  visibility: string
  folder: string
  description: string
  fields: string[]
  external: boolean
  /** 0 = centre ; > 0 sortantes (à droite) ; < 0 entrantes (à gauche). */
  level: number
}

export interface RawGraphEdge {
  from: string
  to: string
  field: string
  kind: 'field' | 'list' | 'map' | 'foreign_key' | 'depends_on' | 'inherits'
  cardinality: string
  direction: 'outgoing' | 'incoming'
  virtual?: string
}

export interface RawGraph {
  center: string
  depth: number
  truncated: boolean
  nodes: RawGraphNode[]
  edges: RawGraphEdge[]
}

/** Une classe du diagramme de classes d'un objet raw : `id` est son nom dans le texte Mermaid
 * (l'identifiant de la boîte dans le composant `<urban-class>`), `slug` et `file` désignent
 * l'objet raw qu'elle montre (vides pour un type externe non collecté). */
export interface RawClassDiagramClass {
  id: string
  slug: string
  file: string
  title: string
  external: boolean
  /** Dossier de l'objet dans l'arbre de l'explorateur (selon le mode), comme un nœud du graphe. */
  folder: string
  /** Clé de la boîte, stable d'une collecte à l'autre : `<source>/<fichier>`, ou `/ext:<nom>`
   *  pour un type externe. Sa place se range sous cette clé (ticket d3011223). */
  place: string
}

/** Diagramme de classes d'un objet raw et de son voisinage (ticket docflow 3e4c5040) : le
 * texte `classDiagram` généré par le serveur depuis l'index, jamais stocké. Chaque classe
 * collectée est une boîte par référence (`extend`, `reference.cle` = `<source>/<fichier>`) :
 * ses attributs viennent de `getRawClassSchema`. `center` : la classe de l'objet ouvert ;
 * `truncated` : plafond de la vue graphe atteint. */
export interface RawClassDiagram {
  mermaid: string
  extend: ClassExtend
  center: string
  depth: number
  truncated: boolean
  classes: RawClassDiagramClass[]
}

export interface RawSearchResult extends RawObjectItem {
  source: string
  folder: string
}

/** Critères de la recherche de l'explorateur, combinés en ET côté serveur. */
export interface RawSearchCriteria {
  mode: RawExplorerMode
  sources: string[]
  /** Dossier (et ses sous-dossiers) ; ignoré par le serveur pour plusieurs sources. */
  path: string
  q: string
  tag: string
  visibilities: string[]
  kind: string
  badge: string
  /** Nouveaux ou modifiés depuis la dernière revue de la source. */
  changed: boolean
  hideExcluded: boolean
  /** schema | openapi | markdown (ticket 915c76d2) ; vide : toutes. */
  family?: string
}

export interface RawSearchResponse {
  results: RawSearchResult[]
  /** Contrats complets trouvés par le texte (nom d'origine, titre, version, chemin). */
  contracts?: RawContractItem[]
  truncated: boolean
  /** Par source cherchée : objets correspondants par dossier (sous-dossiers compris, « » = source). */
  tree_counts: Record<string, Record<string, number>>
  /** Valeurs présentes dans la portée, indépendamment des autres filtres. */
  facets: { tags: string[]; visibilities: string[]; kinds: string[]; badges: string[] }
}

export interface CurationObjectItem {
  path: string
  title: string
  kind: string
  fields: number
  retained: 'none' | 'partial' | 'full'
  orphan: boolean
  excluded: boolean
  excluded_by: string
}

export interface TriRule {
  target: string
  pattern: string
  kind: string
  label?: string
}

export interface SourceRules {
  rules: TriRule[]
  targets: string[]
  kinds: string[]
}

export interface CurationField {
  name: string
  type: string
  retained: boolean
  ref: boolean
  missing: boolean
}

export interface CurationObjectDetail {
  path: string
  title: string
  fields: CurationField[]
}

export interface CurationAssetSummary {
  source: string
  path: string
  title: string
  kind: string
  parser: string
  origin: string
  folder: string
  property_count: number
  raw_fields: number
  undescribed: number
  described: boolean
  modified: boolean
  orphan: boolean
  property_names: string[]
  /** Badges de classification effectifs de l'asset (un par schéma ayant une valeur). */
  classification: ClassBadgeValue[]
  /** Tous les niveaux effectifs, champs compris, en « schéma/niveau » (filtre). */
  class_levels: string[]
  /** Liens de référentiel partiels ou cassés (ticket 8269c642). */
  referentiel_issues?: number
  /** Niveau de certification (ticket bee7bfb1), null sans niveau. */
  certification?: AssetCertification | null
}

/** Niveau de certification d'un asset : celui de plus bas rang ; `conflict` s'il en porte plusieurs. */
export interface AssetCertification {
  id: string
  name: string
  rank: number
  icon: string
  tag: string
  conflict: boolean
}
/** Un niveau proposé à l'assignation (ticket bee7bfb1). */
export interface CertificationChoice {
  id: string
  name: string
  rank: number
  icon: string
  tag: string
  restricted: boolean
  description: string
}

// Classification (ticket 5e8680d7).
export interface ClassLevel {
  name: string
  label: string
  short_name: string
  rank: number
  color: string
}
export interface ClassScheme {
  id: string
  name: string
  badge_prefix: string
  multi_value: boolean
  levels: ClassLevel[]
}
export interface ClassBadgeValue {
  scheme: string
  values: string[]
  declared: boolean
  extra: number
}
export interface AssetSchemeValue extends ClassBadgeValue {
  declared_value: string[]
  derived_from: string[]
  gap: { field: string; level: string } | null
  invalid: boolean
}
export interface AssetGovernance {
  schemes: ClassScheme[]
  object: AssetSchemeValue[]
  fields: {
    name: string
    values: Record<string, string[]>
    /** Schéma → règle, pour les valeurs posées par règle (ticket 568a0547). */
    rules?: Record<string, { rule: string; rule_name: string }>
  }[]
  invalid: { field: string; scheme: string; value: string; reason: string }[]
}
export interface InvalidClassification {
  source: string
  path: string
  title: string
  field: string
  scheme: string
  value: string
  reason: string
}

export interface CurationAssetProperty {
  name: string
  business_name: string
  type: string
  format: string
  max_length: number | null
  ref: { source: string; path: string; title: string; kind: string; retained: boolean } | null
  external: string
  description: string
  missing: boolean
  referentiel?: ReferentielLink | null
  /** Description venue de la source (f578d601), affichée si rien n'est rédigé. */
  source_description?: string
  /** Valeurs déclarées dans raw comparées au référentiel lié (ticket 4cbb5f50). */
  referentiel_values?: ReferentielValuesCheck | null
}

/** Écart entre les valeurs que raw déclare et celles du référentiel lié (ticket 4cbb5f50). */
export interface ReferentielValuesCheck {
  referentiel: string
  property: string
  declared: string[]
  /** Déclarées dans raw, absentes du référentiel (avertissement). */
  missing: string[]
  /** Du référentiel, jamais déclarées par l'application (information). */
  unused: string[]
}

/** Lien d'une propriété d'asset vers une propriété de référentiel (ticket 8269c642). */
export interface ReferentielLink {
  referentiel: string
  title: string
  schema: string
  property: string
  group: string
  /** Rang dans la clé (1…), 0 hors clé. */
  key_index: number
  key_size: number
  linked_keys: number
  status: 'ok' | 'partial' | 'broken'
  missing: string[]
  members: string[]
}

export interface LinkTarget {
  name: string
  title: string
  schema: string
  key: string[]
  properties: { name: string; type: string }[]
}

export interface CurationAssetDetail extends CurationAssetSummary {
  /** Niveaux de certification de la branche, pour le choix (ticket bee7bfb1). */
  certifications?: CertificationChoice[]
  description: string
  source_description?: string
  business_name: string
  properties: CurationAssetProperty[]
  /** Membres d'une enum (ticket a972e813), à la place des propriétés qu'elle n'a pas. */
  enum_members?: EnumMember[]
  governance: AssetGovernance
}

export interface EnrichValues {
  business_name: string
  description: string
  concept: string
  tags: string[]
}

export interface EnrichScope extends EnrichValues {
  name: string
  readonly: Record<string, unknown>
}

/** Tag posé par une règle sur l'objet raw d'origine d'un asset (ticket c3439b15). */
export interface RawRuleTag {
  tag: string
  rule_name: string
  /** Titre de la classe mère dont il descend ; vide si l'objet satisfait la règle. */
  via_title: string
}

export interface EnrichView {
  path: string
  title: string
  object: EnrichScope
  fields: EnrichScope[]
  /** Tags hérités du raw, en lecture, à part de `object.tags` (ceux de l'asset). */
  raw_tags?: RawRuleTag[]
}

export interface ReviewFieldChange {
  name: string
  change: 'changed' | 'appeared' | 'disappeared'
  type: string
  lost_enrichment: string[]
}

export interface ReviewObjectItem {
  path: string
  title: string
  status: 'retained-touched' | 'object-disappeared' | 'new'
  fields: ReviewFieldChange[]
}

export interface ReviewResult {
  /** Tête publiée : base de la comparaison, et garde des décisions (review_stale). */
  head_sha: string
  objects: ReviewObjectItem[]
}

/** Vue « Modifications » : mon brouillon rangé par source (ticket aad1d3c6). */
export interface DraftChangedObject {
  file: string
  title: string
  state: 'created' | 'modified' | 'deleted' | 'orphan'
  /** Dossier dans l'explorateur (mode `mode` de la réponse) ; null : plus d'objet à ouvrir. */
  folder: string | null
  /** Fichier du brouillon que la fusion ouvre (ticket 173c6ed6) ; null : hors du brouillon. */
  path: string | null
}

export interface DraftChangedFile {
  path: string
  state: 'created' | 'modified' | 'deleted'
}

export interface DraftSourceChanges {
  slug: string
  label: string
  /** Fichiers d'un `raw/` resté dans le dépôt dont le brouillon écrit la suppression
   * (ticket 1e5b3664 : raw vit en base, le bloc Sources ne montre plus ses objets). */
  raw_removed: number
  assets: DraftChangedObject[]
  orphans: DraftChangedObject[]
  other: DraftChangedFile[]
}

/** Les sources dont la vue garde des fichiers sous `raw/`, et leur total (0 : pas d'avis). */
export interface LeftoverRaw {
  files: number
  sources: { source: string; files: number }[]
}

export interface DraftChanges {
  count: number
  mode: RawExplorerMode
  sources: DraftSourceChanges[]
  other: DraftChangedFile[]
}

export interface ReviewFieldRef {
  path: string
  name: string
}

export interface ReviewApplyBody {
  head_sha: string
  apply_fields: ReviewFieldRef[]
  take_fields: ReviewFieldRef[]
  remove_fields: ReviewFieldRef[]
  remove_objects: string[]
  retain_objects: string[]
}

export interface RailLine {
  ref: string
  name: string
  slug: string
  kind: string
  lane: number
  shape: string
}
export interface RailNode {
  sha: string
  short: string
  lane: number
  row: number
  kind: 'commit' | 'version' | 'unpublished'
  subject: string
  author: string
  date: string
  is_switch: boolean
  is_merge: boolean
  number: number | null
  label: string | null
  version_author: string | null
}
export interface RailEdge {
  child: string
  parent: string
  from_lane: number
  to_lane: number
  from_row: number
  to_row: number | null
  kind: 'normal' | 'switch' | 'merge'
}
export interface CommitFileChange {
  status: string
  path: string
  additions: number | null
  deletions: number | null
}
export interface CommitDetails {
  sha: string
  short: string
  parents: string[]
  author: string
  date: string
  committer: string
  committed: string
  subject: string
  body: string
  files: CommitFileChange[]
  files_total: number
}
export interface ExportTheme {
  colors: Record<string, string>
  defaults: Record<string, string>
  changed: string[]
}
export interface RailMapData {
  lines: RailLine[]
  nodes: RailNode[]
  edges: RailEdge[]
  total: number
  offset: number
  limit: number
  has_more: boolean
}

export type TagRuleCondition = 'inherits' | 'annotation' | 'name' | 'path' | 'field' | 'kind'
export const TAG_RULE_CONDITIONS: TagRuleCondition[] = [
  'inherits',
  'annotation',
  'name',
  'path',
  'field',
  'kind',
]

/** Règle de tags telle qu'écrite dans `governance/tag-rules/<id>.yaml`. */
export interface TagRuleInput {
  name: string
  description?: string
  enabled: boolean
  files: string[]
  /** Types de source visés (39e009e0) ; `files` ou `sources` suffit. */
  sources?: string[]
  match: 'any' | 'all'
  when: Partial<Record<TagRuleCondition, string[]>>
  tags: string[]
  inherit_tags: boolean
}

/** Profil de relations virtuelles (b5f333b4), `governance/relation-profiles/<id>.yaml`. */
export interface RelationRuleInput {
  column: string
  table: string
  target_column: string
  kinds?: string[]
}
export interface RelationProfileInput {
  name: string
  description?: string
  rules: RelationRuleInput[]
}
export interface RelationProfileFile {
  id: string
  path: string
  profile: (RelationProfileInput & { id: string }) | null
  errors: string[]
  builtin: boolean
  /** Profil fourni remplacé par une version de l'espace (ticket 1bce7eb9). */
  customized?: boolean
}
export interface RelationPreview {
  relations: number
  examples: { file: string; title: string; field: string; target: string; column: string; profile: string }[]
  unresolved: number
  unresolved_examples: { file: string; title: string; field: string; wanted: string; reason: string }[]
}

export interface TagRuleFile {
  id: string
  path: string
  /** Absente quand le fichier est invalide (voir `errors`). */
  rule: (TagRuleInput & { id: string }) | null
  errors: string[]
  /** Règle fournie par Ossie : non modifiable, seulement activable / désactivable. */
  builtin: boolean
}

export interface TagRuleHits {
  objects: number
  inherited: number
  examples: { slug: string; file: string; title: string; folder: string; inherited: boolean }[]
}

export interface GovernedTag {
  id: string
  owner: string
  description: string
  links: Record<string, string>
  properties: Record<string, string | number | boolean>
  created_at: string
  updated_at: string
  // Faux : tag posé par une règle active, pas encore enregistré dans le
  // vocabulaire (bug 44931826). `rules` : noms des règles actives qui le posent.
  stored?: boolean
  /** Nombre d'assets de la vue qui portent le tag (ticket db130ab5). */
  assets?: number
  rules?: string[]
}
/** Un asset qui porte un tag (ticket db130ab5). */
export interface TaggedAsset {
  source: string
  path: string
  title: string
  tags: string[]
}

export interface GovernedTagInput {
  id?: string
  owner: string
  description: string
  links: Record<string, string>
  properties: Record<string, string | number | boolean>
}

export interface Certification {
  id: string
  slug: string
  name: string
  rank: number
  description: string
  criteria: string
  tag: string
  icon: string
  restricted: boolean
  created_at: string
  updated_at: string
  /** Nombre d'assets qui portent le niveau (ticket bee7bfb1). */
  assets?: number
}
export interface CertificationInput {
  name: string
  slug?: string
  rank: number
  description: string
  criteria: string
  tag: string
  icon: string
  restricted: boolean
}

// Règles de classification (ticket cfc33d51) : classent les champs raw.
export const CLASSIFICATION_RULE_CONDITIONS = ['field', 'type', 'tag', 'class'] as const
export type ClassificationRuleCondition = (typeof CLASSIFICATION_RULE_CONDITIONS)[number]
export interface ClassificationRuleInput {
  name: string
  description: string
  enabled: boolean
  files: string[]
  match: 'any' | 'all'
  when: Partial<Record<ClassificationRuleCondition, string[]>>
  scheme: string
  values: string[]
}
export interface ClassificationRuleFile {
  id: string
  path: string
  rule: (ClassificationRuleInput & { id: string }) | null
  errors: string[]
  /** Fournie par Ossie (ticket c7ce55aa) : désactivable, pas modifiable. */
  builtin?: boolean
  /** Retraits mémorisés de ses valeurs (ticket 77ce0d79). */
  removals?: number
}
export interface ClassifiedObject {
  source: string
  file: string
  title: string
  origin: string
  folder?: string
  fields: string[]
}
export interface FieldClassification {
  scheme: string
  values: string[]
  rule: string
  rule_name: string
}
/** Valeur posée par règle retirée d'un champ, mémorisée (ticket 77ce0d79). */
export interface ClassificationRemoval {
  object: string
  field: string
  scheme: string
  rule: string
  title: string
}

export interface ClassificationLevel {
  id: string
  name: string
  label: string
  short_name: string
  rank: number
  description: string
  criteria: string
  color: string
  icon: string
  position: number
  // Déclarations du niveau dans la vue (ticket 71b8151e) : sur l'objet d'un asset, sur un champ.
  used_assets?: number
  used_fields?: number
}
export interface ClassificationScheme {
  id: string
  name: string
  description: string
  badge_prefix: string
  multi_value: boolean
  is_primary: boolean
  display_order: number
  levels: ClassificationLevel[]
  // Assets et champs qui déclarent une valeur de ce schéma (ticket 71b8151e).
  used_assets?: number
  used_fields?: number
}
export interface SchemeInput {
  id?: string
  name: string
  description: string
  badge_prefix: string
  multi_value: boolean
  is_primary: boolean
  levels?: LevelInput[]
}
export interface LevelInput {
  name: string
  label: string
  short_name: string
  rank: number
  description?: string
  criteria?: string
  color?: string
  icon?: string
}

export type ApiKeyItem = {
  id: string
  label: string
  prefix: string
  agent_profile: { id: string; name: string }
  state: 'active' | 'revoked'
  created_at: string
  created_by: string | null
  revoked_at: string | null
  revoked_by: string | null
  last_used_at: string | null
}

export type ApiKeyOptions = {
  endpoint: string
  endpoint_configured: boolean
  agent_profiles: {
    id: string
    name: string
    description: string
    primitives: string[]
    grantable: boolean
    beyond: string[]
  }[]
}

export type UsableAgentProfile = {
  id: string
  name: string
  description: string
  granted: string[]
  withheld: string[]
}

export type OAuthConsentRequest = {
  client: { id: string; name: string; redirect_uri: string }
  agent_profiles: UsableAgentProfile[]
  current_agent_profile_id: string | null
}

export type AgentConnection = {
  id: string
  client: { id: string; name: string }
  agent_profile: { id: string; name: string }
  user: string
  state: 'active' | 'revoked'
  created_at: string
  updated_at: string
  last_used_at: string | null
  revoked_at: string | null
}

export type AgentProfileItem = {
  id: string
  slug: string
  name: string
  description: string
  primitives: string[]
  all_read: boolean
  is_builtin: boolean
  effective: string[]
  used_by: { keys: string[]; connections: string[] }
}

export type PrimitiveSpec = {
  id: string
  domain: string
  access: 'read' | 'write'
  capability: string
  person_only: boolean
}

export type AgentProfileBody = {
  name: string
  slug?: string
  description: string
  primitives: string[]
  all_read: boolean
}

export type FoundContract = {
  path: string
  /** supported | unsupported (Swagger 2.0) | invalid (mal formé) */
  status: 'supported' | 'unsupported' | 'invalid'
  title: string
  version: string
  openapi: string
  error: string
  /** openapi | graphql | wsdl | avro : l'id du parseur qui le prendrait (tickets e98c93a1, a4aa2865). */
  format: string
}

/** Un diagramme trouvé par « Rechercher les diagrammes » (ticket ee2949c2). */
export type FoundDiagram = {
  path: string
  /** Rang du diagramme dans son fichier (un fichier PlantUML peut en porter plusieurs). */
  block: number
  line: number
  format: 'plantuml' | 'mermaid'
  kind: string
  title: string
  /** Nombre d'éléments nommés. */
  elements: number
  /** supported | invalid (mal formé) */
  status: 'supported' | 'invalid'
  error: string
  detail: string
}

// Domaines (tickets a7baaaa3, 36d35a88) : un domaine = un modèle Ossie.
export interface DomainAssetRef {
  source: string
  path: string
  /** Nom du dataset dérivé dans ce domaine (résumé des domaines, ticket a35376b9). */
  dataset?: string
}
export interface DomainField {
  name: string
  expression: string
  description: string
  label: string
  datatype: string
  property: string
  /** Lien de référentiel (tickets 65235f64, 80bb56af) ; `inherited` : recopié de l'asset. */
  referentiel?: (ReferentielLink & { inherited: boolean }) | null
}
export interface DomainDataset {
  name: string
  source: string
  consultable: boolean
  derived: boolean
  asset: DomainAssetRef | null
  description: string
  fields: DomainField[]
  primary_key: string[]
  unique_keys: string[][]
  /** Dataset dérivé (ticket f4cf2f77) : `orphan` l'objet raw de l'asset a disparu,
   * `missing` l'asset n'est plus retenu ; null pour un dataset manuel. */
  asset_state?: 'ok' | 'orphan' | 'missing' | null
  /** Propriétés de l'asset que le dataset ne reprend pas : proposées, jamais ajoutées seules. */
  available_fields?: { name: string; datatype: string }[]
  /** Dataset dérivé (ticket c3439b15) : tags propres de son asset, et tags hérités du raw. */
  asset_tags?: string[]
  raw_tags?: RawRuleTag[]
  /** Dataset dérivé d'une enum (ticket a972e813) : les membres de son asset. */
  enum_members?: EnumMember[]
}
/** Effet d'une écriture d'asset sur un dataset dérivé d'un domaine (ticket f4cf2f77). */
export interface DomainChange {
  domain: string
  dataset: string
  kind:
    | 'datatype'
    | 'field_removed'
    | 'relationship_removed'
    | 'reference_removed'
    | 'primary_key_removed'
    | 'unique_key_removed'
  name: string
  before: string
  after: string
}
// Dataset manuel (ticket 1c68a20a).
export interface ManualFieldBody {
  name: string
  expression: string
  datatype: string
  description: string
  /** Nom avant modification : un renommage (les liens suivent), pas un remplacement. */
  previous: string
}
export interface ManualDatasetBody {
  name: string
  consultable: boolean
  source: string
  description: string
  fields: ManualFieldBody[]
  primary_key: string[]
  unique_keys: string[][]
  /** Appliquer même si des liens du domaine sont touchés (sinon 409 qui les liste). */
  confirm?: boolean
}
export interface DomainImpact {
  /** `metric` : une métrique de modèle suit le renommage du dataset (ticket 68acadff).
   * `definition` (clé) et `carto_object` (`type/CLÉ`) : citations hors du domaine qui
   * suivent le renommage (ticket a35376b9). */
  kind: 'relationship' | 'reference' | 'metric' | 'definition' | 'carto_object'
  /** Vide quand `count` est présent : citation que la personne ne peut pas lire. */
  name: string
  /** `forbidden` (pas le droit de la modifier) et `locked` (objet importé verrouillé) :
   * bloquants, le renommage est refusé (corrections du 05/12/2026). */
  effect: 'follows' | 'removed' | 'forbidden' | 'locked'
  /** Nombre de citations regroupées, sans leurs identifiants (droit de lecture absent). */
  count?: number
}
export interface DomainSummary {
  /** Slug : nom des fichiers et du modèle Ossie. */
  name: string
  /** Libellé saisi (le slug à défaut). */
  label: string
  description: string
  consultable: number
  virtual: number
  assets: DomainAssetRef[]
  warnings: string[]
}
export interface DomainRelationship {
  name: string
  from_dataset: string
  to_dataset: string
  from_columns: string[]
  to_columns: string[]
}
/** Une boîte d'un diagramme de datasets : `id` est son identifiant dans `<urban-class>`,
 * `key` la clé de son dataset (`<domaine>/<dataset>`, la `reference.cle` de l'annexe).
 * `found` faux : le dataset n'est plus dans son domaine, la boîte est dite « introuvable ».
 * `place` : la clé sous laquelle se range sa position (ticket 2edcc93e) — le nom du dataset
 * dans le diagramme d'un domaine ou d'un dataset, sa clé dans un diagramme ajouté. */
export interface DiagramEntity {
  id: string
  domain: string
  dataset: string
  consultable: boolean
  key: string
  found: boolean
  place: string
}
/** Positions de boîtes à ranger, par clé de rangement (`DiagramEntity.place`). */
export type DiagramPositions = Record<string, { x: number; y: number }>
/** Une liaison dessinée : une relationship du domaine (trait plein), une référence Ossie
 * (pointillé, décision 8 de l'epic dfd37035) ou un lien propre à un diagramme ajouté
 * (`link`). `from` et `to` sont les clés de ses deux datasets. */
export interface DiagramRelation {
  id: string
  kind: 'relationship' | 'reference' | 'link'
  name: string
  domain: string
  from: string
  to: string
}
/** Diagramme entité-relation de datasets (tickets docflow ca36a0b8, 5d908702, 947f7416 et
 * 579e0064) : le texte `erDiagram` généré par le serveur depuis les domaines, jamais stocké ;
 * son annexe, où chaque entité référence son dataset (`contenu: reference`, le contenu vient
 * de `getDomainDiagramSchema`) et porte la position rangée pour elle ; et ce qui relie le
 * dessin aux domaines. `skipped` : relationships non dessinées (un de leurs datasets n'est
 * plus dans le domaine). `revision` : empreinte de ce que le diagramme montre. */
export interface DomainDiagram {
  mermaid: string
  extend: ClassExtend
  entities: DiagramEntity[]
  relations: DiagramRelation[]
  skipped: string[]
  revision: string
}
/** Un dataset désigné par son domaine et son nom, dans un diagramme ajouté (579e0064). */
export interface DiagramDatasetRef {
  domain: string
  dataset: string
}
export interface AddedDiagramObject extends DiagramDatasetRef {
  position: { x: number; y: number } | null
}
/** Lien propre à un diagramme ajouté : graphique, il n'écrit rien dans un domaine. */
export interface AddedDiagramLink {
  from: DiagramDatasetRef
  to: DiagramDatasetRef
  label: string
}
/** Un diagramme ajouté à un domaine : ce qui est rangé et le diagramme à dessiner. */
export interface AddedDiagram {
  slug: string
  name: string
  objects: AddedDiagramObject[]
  links: AddedDiagramLink[]
  diagram: DomainDiagram
}
export interface AddedDiagramSummary {
  slug: string
  name: string
  objects: number
  links: number
  /** Code d'erreur d'un fichier écrit à la main illisible ou invalide. */
  error: string | null
}
/** Les diagrammes ajoutés au domaine et les datasets qu'on peut y choisir (tous les
 * domaines de la branche). */
export interface AddedDiagramList {
  diagrams: AddedDiagramSummary[]
  datasets: { domain: string; domain_label: string; dataset: string; consultable: boolean }[]
}
export interface AddedDiagramInput {
  name: string
  objects?: { domain: string; dataset: string; position?: { x: number; y: number } | null }[]
  links?: AddedDiagramLink[]
}
export interface DomainReference {
  name: string
  from_dataset: string
  field: string
  to_dataset: string
  kind: string
  cardinality: string
}
/** Métrique de modèle (ticket 68acadff) : écrite dans le document Ossie de ses datasets. */
export interface DomainMetric {
  name: string
  expression: string
  datasets: string[]
  datatype: string
  description: string
  consultable?: boolean
}
export interface DomainDetail extends DomainSummary {
  datasets: DomainDataset[]
  relationships: DomainRelationship[]
  references: DomainReference[]
  metrics?: DomainMetric[]
  /** Types de champ proposés (liste d'Ossie 0.3), servis par le serveur. */
  datatypes: string[]
}
/** Document Ossie complet d'un domaine (ticket 02705240) : ses datasets consultables, ou
 * ses datasets virtuels. */
export type DomainOssieKind = 'consultable' | 'virtual'
/** Nom du fichier téléchargé, le même que celui que le serveur donne (validé par Gael). */
export function ossieDocumentName(domain: string, kind: DomainOssieKind): string {
  return kind === 'consultable' ? `${domain}.ossie.yaml` : `${domain}.virtuel.ossie.yaml`
}
export interface DomainLink {
  id: string
  kind: 'relationship' | 'reference'
  from_dataset: string
  to_dataset: string
  field: string
  ref_kind: string
  cardinality: string
  to_column: string
}
export interface DomainPlan {
  added: DomainDataset[]
  already: string[]
  links: DomainLink[]
  ignored: { source: string; path: string; title: string }[]
}
export interface DomainAddBody {
  assets: DomainAssetRef[]
  with_references: boolean
  links?: string[] | null
}

// Journal d'audit (ticket cf4434da).
export interface AuditEvent {
  at: string
  actor_label: string
  actor_id: string | null
  action: 'created' | 'updated' | 'deleted'
  object_type: string
  object_id: string
  object_label: string
  detail: Record<string, unknown>
  /** « db » : table d'audit ; « git » : commit publié de la gouvernance. */
  origin: 'db' | 'git'
  ref: string
}
export interface AuditPage {
  events: AuditEvent[]
  next: string | null
  types: string[]
}

// --- Cartographie (epic « Cartographie — types et objets », ticket e7521e80) --------------

export interface CartoAttribute {
  name: string
  label: string
  type: string
  /** Valeurs ArchiMate (stockées) et leur libellé français (affiché). */
  values: { value: string; label: string }[]
  /** Libellé affiché quand l'attribut est absent. */
  unset: string
}

export interface ArchimateTypeInfo {
  name: string
  kind: 'element' | 'relation'
  layer: string
  label: string
  definition: string
  /** Pictogramme SVG d'un trait (`currentColor`), servi par Ossie. */
  icon: string
  attributes: CartoAttribute[]
  /** Types de relation auxquels ce type peut prendre part. */
  relations: string[]
  /** Relation : comment elle se lit depuis sa source (out) et depuis sa cible (in). */
  verbs: { out: string; in: string }
  /** Standards de détail (`x-details`) permis sur ce type, le premier par défaut
   * (ticket 53812186) ; absent ou vide : le type n'a pas de document de détail. */
  details?: CartoDetailStandard[]
}

export interface CartoCatalog {
  archimate: string
  layers: { key: string; label: string }[]
  base: { name: string; type: string; required: boolean }[]
  types: ArchimateTypeInfo[]
  /** Les points de vue ArchiMate (identifiant d'Archi, libellé français). */
  /** `purpose` : la raison du point de vue, montrée au survol (ticket 773a9504). */
  viewpoints?: { id: string; label: string; purpose?: string }[]
}

/** Standard d'un document qui détaille les objets d'un type (`x-details`, ticket 2b16e67b). */
export type CartoDetailStandard = 'bpmn' | 'dmn' | 'sequence'
/** Le choix « Document de détail » de la fenêtre « Ajouter un type » ('' : aucun). */
export type CartoDetails = CartoDetailStandard | ''

/** Un document de détail rattaché à un objet d'un type (ticket 2e089666). */
export interface CartoDetailDocument {
  standard: CartoDetailStandard
  key: string
  name: string
  /** L'objet détaillé, `type/CLÉ`. */
  detail_of: string
}

/** Motif du trait d’un type de relation (`x-style`, ticket 19e6b7fe). */
export type CartoRelationStylePattern = 'plein' | 'tirets' | 'pointilles'

/**
 * Style du trait des relations d’un type (`x-style`, ticket 19e6b7fe) : la forme exacte du
 * `RelationStyle` d’urban-archimate, transmise telle quelle aux dessins. Un champ absent
 * suit la notation.
 */
export interface CartoRelationStyle {
  motif?: CartoRelationStylePattern
  /** Couleur CSS `#rrggbb`. */
  couleur?: string
  /** De 1 à 6 px. */
  epaisseur?: number
}

export interface CartoTypeSummary {
  slug: string
  title: string
  archimate: string
  /** Standards de détail effectifs du type (`x-details`, tickets 2b16e67b, 53812186 et 2e089666) : plusieurs possibles, vide : aucun. */
  details?: CartoDetailStandard[]
  /** Trigramme du type (`x-trigram`, ticket 68e9dbd1) ; '' : aucun (type d’avant le ticket). */
  trigram?: string
  /** Style du trait d’un type de relation (ticket 19e6b7fe), champs valides seulement ; null : la notation. */
  style?: CartoRelationStyle | null
  /** Type de relation « vu comme un objet » (`x-as-object`, ticket 09a64d56) : l'onglet Objets le classe avec les éléments. */
  as_object?: boolean
  /** Type « associable aux sources » (`x-source-owner`, ticket de0043eb) : ses objets peuvent être propriétaires d'un contrat. */
  source_owner?: boolean
  path: string
  properties: number
  objects: number
  /** created : créé dans le brouillon, pas encore publié ; modified : modifié. */
  state: 'created' | 'modified' | null
}

/** L'aperçu d'un type au survol de sa vignette (Gael, 13/12/2026) : sa description, et ses
 * sources et destinations possibles selon la règle effective. Relation : des slugs de types
 * d'objet ; objet : le type relié et les types de relation qui le permettent. */
export type CartoTypeOverview = {
  /** Les verrous du type : le cadenas de sa vignette (Gael, 13/12/2026). */
  locks: { imported: boolean; creation: boolean }
} & (
  | { description: string; relation: true; sources: string[]; destinations: string[] }
  | {
      description: string
      relation: false
      sources: { type: string; relations: string[] }[]
      destinations: { type: string; relations: string[] }[]
    }
)

export interface CartoTypeDetail {
  slug: string
  title: string
  /** Sa description (mot-clé `description` du schéma, Gael 13/12/2026) ; '' : aucune. */
  description?: string
  archimate: string
  /** Trigramme du type (`x-trigram`, ticket 68e9dbd1) ; '' : aucun, à saisir dans la fiche. */
  trigram?: string
  /** Style du trait d’un type de relation (ticket 19e6b7fe), champs valides seulement ; null : la notation. */
  style?: CartoRelationStyle | null
  /** Type de relation « vu comme un objet » (`x-as-object`, ticket 09a64d56). */
  as_object?: boolean
  /** « Associable aux sources » effectif (`x-source-owner`, ticket de0043eb). */
  source_owner?: boolean
  /** La case « Associable aux sources » se propose sur ce type : composant ou service applicatif seulement. */
  source_owner_allowed?: boolean
  /** Icône des objets du type dans les séquences (`x-sequence-icon`, enabler 45ff9e2d) ; null : aucune. */
  sequence_icon?: string | null
  /** Standards de détail effectifs du type (`x-details`, tickets 2b16e67b, 53812186 et 2e089666) : plusieurs possibles, vide : aucun. */
  details?: CartoDetailStandard[]
  /** Les documents de détail rattachés à ses objets, tous standards (ticket 2e089666). */
  detail_documents?: CartoDetailDocument[]
  path: string
  /** Le document du type (title, x-archimate, type, properties, required). */
  document: Record<string, unknown>
  yaml: string
  objects: number
  /** Propriété ajoutée → nombre d'objets qui y ont une valeur. */
  usage: Record<string, number>
  /** Le schéma des propriétés d'un objet de ce type (attributs ArchiMate + ajoutées). */
  object_schema: Record<string, unknown>
  state: 'created' | 'modified' | null
  problems: { path: string; code: string; detail: string; field: string }[]
  /** Onglet « Relations » : chaque type de relation de l'espace et les types
   * cibles qu'ArchiMate permet depuis ce type (les écarts sont dans `document`). */
  relations: { relation: string; title: string; archimate: string; archimate_targets: string[] }[]
  space_types: { slug: string; title: string; archimate: string; trigram?: string }[]
  /** Catégories des propriétés ajoutées (ticket fc3d76ee), lues du fichier d'extension. */
  categories: CartoCategories
  /** `cartographie/types/<slug>.extend.yaml`. */
  extend_path: string
  /** Contraintes des propriétés (ticket 1a0b1abb) ; `editable` faux : lien à clé composée. */
  constraints?: CartoConstraint[]
  /** Problèmes des contraintes (cible disparue, propriété inconnue…). */
  constraint_problems?: { path: string; code: string; detail: string; field: string }[]
  /** Champs calculés (ticket 3846b80d), propriétés de base comprises. */
  computed?: CartoComputed[]
  /** Problèmes des calculs (propriété inconnue, template illisible). */
  computed_problems?: { path: string; code: string; detail: string; field: string }[]
  /** Règles par couple de la page Relations (ticket 692dcd89). */
  relation_computed?: CartoRelationComputed[]
  /** Étiquettes des liens dans les diagrammes (types de relation, ticket 159bdc09). */
  labels?: CartoTypeLabel[]
  /** Présentation des objets reliés dans la fiche des objets (ticket 2db5c355). */
  presentations?: CartoPresentation[]
  /** Vues des relations (ticket 9dcdab3d), formats inconnus compris. */
  vues?: CartoView[]
  /** Propriétés masquées dans les grilles des objets (ticket cfb749d4). */
  hidden?: string[]
  /** Réglages d'affichage par propriété (section `proprietes` du fichier d'extension :
   *  catégorie, contrôle…, ticket 2cdb871a). */
  proprietes?: Record<string, Record<string, unknown>>
  /** Les icônes qu'emploient les affichages par valeur ({code: {label, svg}}, ticket 1341837e). */
  icones?: Record<string, { label: string; svg: string }>
  /** Définition propre au type (ticket 46a0d9b1) ; vide : celle d'ArchiMate. */
  definition?: string
  /** Verrous du type (ticket 77515264). */
  verrous?: CartoTypeLocks
  /** Sortes de lien permises aux objets du type (ticket 0318d40d) ; aucune par défaut. */
  liens_permis?: CartoAllowedLinks
  /** Identifiant généré (ticket 7734ac1c) : la règle, active ou non (une règle désactivée garde sa formule). */
  identifiant?: CartoKeyRule
  /** Ce qui ne va pas dans une formule écrite à la main (fichier d'extension). */
  identifiant_problems?: { path: string; code: string; detail: string; field: string }[]
}

/** Identifiant généré d'un type (epic d7de066e, ticket 7734ac1c) : section `identifiant` du fichier d'extension. */
export interface CartoKeyRule {
  actif: boolean
  formule: string
}

/** L'aperçu d'une règle d'identifiant (ticket 02199190) : la clé avec le numéro fictif, ou le refus. */
export interface CartoKeyPreview {
  key: string | null
  key_valid: boolean
  preview_number: string
  error: { code: string; detail: string; message: string } | null
}

/** Les sortes de lien qu'un objet du type peut porter (ticket 0318d40d) : une case par
 *  sorte, réglée dans l'onglet « Relations » du type. */
export interface CartoAllowedLinks {
  contrat: boolean
  dataset: boolean
  documentation: boolean
}

/** Un lien d'un objet vers un contrat : la forme de l'ancienne propriété `contrats` des flux. */
export interface CartoContractLink {
  contrat: string
  operation?: string
  schema?: string
  version?: string
  fichier?: string
}

/** Un lien d'un objet vers un dataset d'un domaine de données. */
export interface CartoDatasetLink {
  domaine: string
  dataset: string
}

/** Un lien d'un objet vers une page de l'espace Documentation (son identité). */
export interface CartoDocumentLink {
  document: string
}

/** Les liens d'un objet, rangés hors de son fichier (ticket 0318d40d). Chaque entrée lue
 *  porte `broken` : le code du signalement, vide si la cible existe. */
export interface CartoObjectLinks {
  allowed: CartoAllowedLinks
  contrats: (CartoContractLink & { broken: string })[]
  datasets: (CartoDatasetLink & { broken: string })[]
  documentation: (CartoDocumentLink & { title: string; broken: string })[]
}

/** Ce qu'on écrit : chaque liste entière. */
export interface CartoObjectLinksBody {
  contrats: CartoContractLink[]
  datasets: CartoDatasetLink[]
  documentation: CartoDocumentLink[]
}

/** Un objet de la cartographie qui cite un dataset ou une page (ticket 0318d40d). */
export interface CartoCitingObject {
  ref: CartoRef
  type: string
  type_title: string
  key: string
  name: string
}

/** Verrous d'un type de la cartographie (ticket 77515264). */
export interface CartoTypeLocks {
  objets_importes: boolean
  creation_bloquee: boolean
}

/** Une étiquette des liens d'un type de relation (`x-etiquettes` d'urban-archimate) :
 *  chemin (`$.nom`, `$.cle`, `$.proprietes.<nom>`) ou texte fixe, couleur facultative. */
export interface CartoTypeLabel {
  valeur: string
  couleur?: string
  /** Couleur de fond, #rrggbb (ticket bc74019b, urban-archimate 0.2.3). */
  fond?: string
  /** Marges en pixels au-dessus et au-dessous de l'étiquette ; absentes = 0. */
  marge_haute?: number
  marge_basse?: number
  /** Largeur en pixels (40 à 600) ; absente : 90 px, celle du composant (ticket 4500481f). */
  largeur?: number
}

/** Un champ calculé d'une propriété du type de relation, pour un couple (relation, cible). */
export interface CartoRelationComputed extends CartoComputed {
  relation: string
  target: string
}

/** Un champ calculé : template JSLT, recalculé à chaque enregistrement ou une seule fois. */
export interface CartoComputed {
  property: string
  template: string
  mode: 'chaque_enregistrement' | 'une_fois'
}

/** Une contrainte d'une propriété : référentiel, type de la cartographie ou domaine. */
export interface CartoConstraint {
  property: string
  kind: 'referentiel' | 'type' | 'domaine'
  target: string
  editable?: boolean
}

/** Exhaustivité d'une propriété (ticket f16cdab5) : ses valeurs distinctes et le nombre d'objets de chacune. */
/** Affichage par valeur d'un type (ticket 65cacaec) : une icône en couleur devant une
 *  valeur d'une propriété liée à un référentiel à clé simple. */
export interface CartoDisplayRule {
  property: string
  value: string
  icon: string
  color: string
}

export interface CartoDisplay {
  slug: string
  rules: CartoDisplayRule[]
  /** Le référentiel `icones` ; null : il n'existe pas encore. */
  icons: { code: string; label: string; svg: string }[] | null
  /** Les propriétés qui peuvent avoir un affichage, avec les valeurs de leur référentiel. */
  properties: { property: string; referentiel: string; values: { value: string; hint: string }[] }[]
}

export interface CartoPropertyValues {
  property: string
  objects: number
  /** Objets sans valeur. */
  empty: number
  /** Objets dont la valeur n'est pas simple (objet) : non listée. */
  other: number
  values: { value: string | number | boolean; count: number }[]
}

/** Ce que le champ « Contrainte » de l'Inspecteur propose (ticket 1a0b1abb). */
export interface CartoConstraintTargets {
  referentiels: {
    name: string
    title: string
    key: { name: string; type: string; title: string }[]
    error: string | null
    /** À usage interne de l'application : non proposé pour être complété (ticket 63337cf5). */
    internal?: boolean
    /** Propriétés obligatoires hors clé sans valeur par défaut (ticket 63337cf5). */
    required_others?: string[]
  }[]
  types: { slug: string; title: string }[]
  domains: { name: string; label: string }[]
}

/** Les catégories d'un type, dans l'ordre, et la catégorie de chaque propriété rangée. */
export interface CartoCategories {
  categories: { slug: string; label: string }[]
  properties: Record<string, string>
}

export interface CartoDates {
  created_at: string
  created_by: string
  updated_at: string
  updated_by: string
}

/** L'identifiant d'un objet de cartographie : `<type>/<CLÉ>` (ticket 421832ee, une clé
 *  n'est unique que dans son type). */
export type CartoRef = string

/** L'adresse d'un objet dans l'API et l'écran : `<type>/<CLÉ>`, chaque partie encodée. */
export function cartoRefPath(ref: CartoRef): string {
  return ref.split('/').map(encodeURIComponent).join('/')
}

/** Un import qui a créé un objet de la cartographie (sa provenance, ticket 3a6ab906). */
export interface CartoImportedBy {
  slug: string
  label: string
  /** Le type de la cartographie dont l'import dépend. */
  type: string
}

/** Tags gouvernés d'un objet (ticket 77a27410) : `known` faux, sorti du vocabulaire. */
export interface CartoObjectTags {
  tags: { tag: string; known: boolean }[]
  vocabulary: string[]
}

export interface CartoObjectSummary {
  /** Les imports qui ont créé l'objet ; vide : saisi à la main. */
  imported_by?: CartoImportedBy[]
  key: string
  type: string
  ref: CartoRef
  type_title: string
  archimate: string
  /** Standards de détail effectifs du type (`x-details`, tickets 2b16e67b, 53812186 et 2e089666) : plusieurs possibles, vide : aucun. */
  details?: CartoDetailStandard[]
  name: string
  excerpt: string
  /** Les premières propriétés renseignées, pour la vignette. */
  properties: { name: string; value: string }[]
  /** Tags gouvernés (ticket 77a27410) ; absent : serveur d'avant. */
  tags?: string[]
  relations: number
  is_relation: boolean
  /** Relation : ses extrémités, `type/CLÉ`. */
  source: CartoRef | null
  target: CartoRef | null
  path: string
  /** Dates et auteurs d'après les commits publiés ; null : seulement dans le brouillon. */
  dates: CartoDates | null
  state: 'created' | 'modified' | null
  /** Sa fiche peut-elle être ouverte (droit « voir » sur son type, ticket 11e4a372) ? Absent : serveur d'avant. */
  viewable?: boolean
}

/** Une propriété proposée en colonne ou en filtre de la vue Objets (ticket 7cbf87be) :
 *  l'union des propriétés des types, une entrée par nom. */
export interface CartoObjectColumn {
  name: string
  title: string
  kind: 'text' | 'number' | 'date' | 'boolean' | 'list'
  array: boolean
  enum: unknown[] | null
  /** Les types qui la portent. */
  types: string[]
  schema: Record<string, unknown>
  display: Record<string, unknown> | null
}

export interface CartoObjectColumns {
  properties: CartoObjectColumn[]
  /** Par objet (`type/CLÉ`), ses valeurs non vides de ces propriétés. */
  values: Record<string, Record<string, unknown>>
  icons: Record<string, { label: string; svg: string }>
  /** Ticket 16802124 : par objet, le label des valeurs de ses propriétés liées à un
   *  référentiel qui a un `x-label` ; absent : la valeur s'affiche. Absent : serveur d'avant. */
  labels?: Record<string, Record<string, string>>
}

/** Les champs calculés d'une relation précise (ticket 12892431) : propriétés et règle
 *  qui s'applique à chacune, avec son origine. */
export interface CartoObjectRules {
  ref: CartoRef
  properties: string[]
  rules: (CartoComputed & { origin: 'type' | 'couple' | 'relation' })[]
}

export interface CartoRelationSide {
  key: string
  ref: CartoRef
  name: string
  type: string
  type_title: string
  archimate: string
  properties: Record<string, unknown>
  /** La description de la relation elle-même (ticket 710c0d8c). */
  documentation?: string
  other: {
    key: string | null
    ref: CartoRef | null
    name: string | null
    type_title: string | null
    exists: boolean
    /** La description de l'objet lié : panneau du diagramme par type (ticket 7f35a574). */
    documentation?: string
    /** Son type et ses propriétés (présentation en chevrons, tickets f827943f, 2db5c355). */
    type?: string | null
    properties?: Record<string, unknown>
    /** Sa fiche peut-elle être ouverte (ticket 11e4a372) ? Absent : serveur d'avant. */
    viewable?: boolean
  }
}

export interface CartoEnd {
  /** Sa fiche peut-elle être ouverte (ticket 11e4a372) ? Absent : serveur d'avant. */
  viewable?: boolean
  key: string | null
  ref: CartoRef | null
  name: string | null
  type_title: string | null
  archimate: string | null
  /** Standards de détail effectifs du type (`x-details`, tickets 2b16e67b, 53812186 et 2e089666) : plusieurs possibles, vide : aucun. */
  details?: CartoDetailStandard[]
  is_relation: boolean
  exists: boolean
}

/** Une extrémité de la fenêtre « Relier ». */
export interface CartoConnectEnd {
  ref: CartoRef
  cle: string
  nom: string
  type_title: string
  archimate: string | null
}

/** Une relation existante entre les deux objets reliés (ticket b7e31e48). */
export interface CartoConnectExisting {
  ref: CartoRef
  cle: string
  nom: string
  type: string
  type_title: string
  archimate: string | null
  sens: 'direct' | 'inverse'
  /** Le document tel que le reçoit le composant (extrémités en clé seule). */
  objet: { chemin: string; data: Record<string, unknown> }
}

export interface CartoConnectChoices {
  source: CartoConnectEnd
  cible: CartoConnectEnd
  existantes: CartoConnectExisting[]
  schemasType: { chemin: string; data: Record<string, unknown> }[]
  regles: Record<string, unknown>[]
  /** Les clés déjà prises, par type de relation. */
  cles: Record<string, string[]>
  /** Les types de relation permis de la source vers la cible, comme `listRelationTypes`
   *  (ticket 520e0dd8 : un seul appel pour toute la fenêtre). */
  permises: { archimate: string[]; types: CartoRelationTypeChoice[] }
  /** Extrémités verrouillées (ticket fb3e6ee5) : créer une relation est grisé, en reprendre une existante reste permis. */
  verrouillees?: CartoRef[]
}

export interface CartoRelationTypeChoice {
  slug: string
  title: string
  archimate: string
  /** Définition propre au type (ticket 46a0d9b1) ; vide : celle du concept ArchiMate. */
  definition?: string
  object_schema: Record<string, unknown>
  /** Réglages d'affichage de ses propriétés (contrôle, ticket 3d47f578). */
  proprietes?: Record<string, Record<string, unknown>>
  /** Les icônes qu'emploient les affichages par valeur ({code: {label, svg}}, ticket 1341837e). */
  icones?: Record<string, { label: string; svg: string }>
  /** Le schéma du type (titre, `x-archimate`, propriétés ajoutées), pour le composant de diagramme. */
  type_schema: Record<string, unknown>
}

/** Un changement de valeur : le chemin de la propriété (`contact.equipe`), l'ancienne
 *  valeur (absente : ajout) et la nouvelle (absente : retrait). */
export interface ValueChange {
  chemin: string
  avant?: unknown
  apres?: unknown
}

/** Une entrée de l'historique d'un objet (ticket 173425d1) : un commit publié, ou ce
 *  que le brouillon change encore (`non_commitee`). */
export interface HistoryEntry {
  commit?: string
  date?: string
  auteur?: string
  message?: string
  changements: ValueChange[]
  non_commitee?: boolean
  illisible?: boolean
}

export interface CartoObjectHistory {
  ref: string
  entrees: HistoryEntry[]
  /** Le curseur de la page suivante ; null : fin. */
  suivant: number | null
}

/** Les propriétés cachées par leur condition d'affichage pour un objet, et les
 *  conditions en erreur (propriété → message ; elle reste affichée), ticket b808461a. */
export interface ConditionState {
  cachees: string[]
  erreurs: Record<string, string>
}

/** Les verrous d'un objet (ticket fb3e6ee5) : sa fiche (`object`), son type (objet importé,
 * `type`), et pour une relation ses extrémités verrouillées (`ends`). `by` : celui que la
 * fiche cite (le type d'abord, la fiche ne pouvant pas le lever). */
export interface CartoObjectLock {
  object: boolean
  type: boolean
  ends: CartoRef[]
  by: 'object' | 'type' | 'end' | null
}

export interface CartoObjectDetail {
  /** Les propriétés cachées par leur condition d'affichage (ticket b808461a). */
  conditions?: ConditionState
  /** Relation : ses deux extrémités, et les types ArchiMate permis entre elles. */
  ends?: { source: CartoEnd; target: CartoEnd }
  rule?: string[]
  key: string
  type: string
  ref: CartoRef
  type_title: string
  archimate: string
  /** Standards de détail effectifs du type (`x-details`, tickets 2b16e67b, 53812186 et 2e089666) : plusieurs possibles, vide : aucun. */
  details?: CartoDetailStandard[]
  name: string
  documentation: string
  properties: Record<string, unknown>
  source: CartoRef | null
  target: CartoRef | null
  path: string
  /** Le fichier de l'objet tel qu'il est stocké (ticket 7dc220a4). */
  yaml?: string | null
  /** Les imports qui ont créé l'objet (ticket 3a6ab906) ; vide : saisi à la main. */
  imported_by?: CartoImportedBy[]
  /** Objet verrouillé (un verrou au moins, voir `lock`) : la fiche est en lecture. */
  locked?: boolean
  /** Ce qui le verrouille (tickets 77515264 et fb3e6ee5), pour le message au survol. */
  lock?: CartoObjectLock
  schema: Record<string, unknown> | null
  relations: { outgoing: CartoRelationSide[]; incoming: CartoRelationSide[] }
  dates: CartoDates | null
  state: 'created' | 'modified' | null
  problems: { path: string; code: string; detail: string; field: string }[]
  /** Les modèles qui le retiennent (epic « Cartographie — modèles et vues »). */
  /** `description` : vide si le modèle n'en a pas (ticket 10c96fa1). */
  models: { slug: string; name: string; description?: string }[]
  /** Les processus BPMN qui le détaillent (epic « Cartographie — processus BPMN »). */
  processes?: string[]
  /** Les décisions DMN qui détaillent l'objet (ticket c5a78542). */
  decisions?: string[]
  /** Les diagrammes de séquence qui détaillent l'objet (epic « Cartographie — diagrammes de séquence »). */
  sequences?: string[]
  /** La description de chaque document de `processes`, `decisions` et `sequences`, par clé,
   *  quand elle n'est pas vide (ticket 000d3a27). */
  detail_descriptions?: { processes: Record<string, string>; decisions: Record<string, string>; sequences: Record<string, string> }
  /** Les diagrammes de séquence qui citent l'objet parmi leurs objets liés
   *  (`diagram.references`, ticket d5c307a2), distincts de ceux qui le détaillent. */
  sequences_citing?: { key: string; name: string; description?: string }[]
  /** Ses valeurs dans les référentiels liés à son type (ticket 43478978). */
  referentiel_links?: CartoObjectReferentielLink[]
  /** Les catégories des propriétés de son type : sections de la fiche (ticket 83c2cf15). */
  categories?: CartoCategories
  /** Les réglages d'affichage des propriétés de son type (contrôle, ticket 3d47f578). */
  proprietes?: Record<string, Record<string, unknown>>
  /** Les icônes qu'emploient les affichages par valeur ({code: {label, svg}}, ticket 1341837e). */
  icones?: Record<string, { label: string; svg: string }>
  /** Ses champs calculés (ticket 3846b80d) : « chaque_enregistrement » en lecture seule. */
  computed?: { property: string; mode: CartoComputed['mode'] }[]
  /** La présentation des objets reliés réglée dans son type (ticket 2db5c355). */
  presentations?: CartoObjectPresentation[]
  /** Vues des relations réglées dans le type, formats livrés seulement (ticket 9dcdab3d). */
  vues?: CartoView[]
}

/** Une présentation des objets reliés (section `presentations` du type) : format,
 *  type de relation, sens, propriété d'ordre de la relation (vide : par nom). */
/** Une colonne d'un tableau (ticket af5d4f3e) : une propriété de la relation ou de
 *  l'objet relié. */
export interface CartoPresentationColumn {
  sur: 'relation' | 'objet'
  propriete: string
}

export interface CartoPresentation {
  format: 'chevrons' | 'tableau' | 'arbre' | 'capacites' | 'treemap'
  relation: string
  sens: 'sortantes' | 'entrantes'
  ordre?: string
  /** D'où vient la propriété d'ordre : la relation (défaut) ou l'objet relié. */
  ordre_sur?: 'relation' | 'objet'
  /** Types des objets reliés à montrer (ticket f827943f) ; absent : tous. */
  objets?: string[]
  /** Titre du bloc dans la fiche (ticket 99ea4fc6) ; absent : le titre du type de relation. */
  titre?: string
  /** Colonnes du tableau, après celle du nom (format `tableau`, ticket af5d4f3e). */
  colonnes?: CartoPresentationColumn[]
  /** Niveaux suivis par un arbre, de 1 à 5 ; absent : 3 (format `arbre`, ticket 1b8195c5). */
  profondeur?: number
  /** Relations montrées en étiquettes sur chaque nœud d'un arbre, 2 au plus (ticket 1fb8fac3). */
  etiquettes?: CartoTreeLabelSpec[]
  /** Texte d'une carte sans étiquette (format `capacites`, ticket 92014f4f) ; absent :
   *  « en amélioration continue ». */
  texte_sans_etiquette?: string
  /** Treemap (ticket faf9d73f) : la taille d'un bloc du deuxième niveau ; absente : tous
   *  égaux. */
  taille?: CartoTreemapSize
  /** Treemap : texte d'un bloc sans valeur ; absent : « en amélioration continue ». */
  texte_sans_valeur?: string
  /** Treemap (ticket 9c0553e1) : la propriété des objets du deuxième niveau qui choisit
   *  la couleur de leur bloc. */
  couleur_par?: string
}

/** Page « Liaisons » (ticket 12fd37ad) : une extrémité d'une relation existante. */
export interface CartoLiaisonEnd {
  ref: CartoRef
  key: string
  name: string
  type: string
}

/** Une relation existante d'une case « Réellement reliées » ; `permise` faux : les règles
 *  ne la permettent plus (signalée à la lecture, `relation_not_allowed`). */
export interface CartoLiaisonRelation {
  ref: CartoRef
  key: string
  name: string
  type: string
  source: CartoLiaisonEnd
  cible: CartoLiaisonEnd
  permise: boolean
}

/** Ce que montre la page « Liaisons » (ticket 12fd37ad), calculé par le serveur avec les
 *  règles en place (table d'Archi, règle effective). Les couples vides ne sont pas rendus. */
export interface CartoLiaisons {
  /** Les types d'objet de l'espace (axes), par libellé. */
  types: { slug: string; title: string; archimate: string; layer: string }[]
  /** Les 11 relations ArchiMate, ordre du catalogue : lettre de la table d'Archi et types
   *  de relation de l'espace qui la spécialisent. */
  relations: { name: string; lettre: string; types: string[] }[]
  relation_types: { slug: string; title: string; archimate: string }[]
  /** Par couple : les relations ArchiMate permises et les écarts de la règle effective —
   *  types de l'espace désactivés par le type source, ou ajoutés hors ArchiMate. */
  permises: { source: string; cible: string; archimate: string[]; desactives: string[]; ajoutes: string[] }[]
  reliees: { source: string; cible: string; types: { slug: string; relations: CartoLiaisonRelation[] }[]; non_permises: number }[]
  /** Relations dont une extrémité n'est pas un type d'objet (une relation) : hors matrice. */
  hors_matrice: CartoLiaisonRelation[]
}

/** Les données d'une vue « Matrice » (ticket a6024b5f), calculées par le serveur :
 *  `lignes[i].groupe` est l'index de son parent dans `groupes` (profondeur 2) ; une case
 *  porte les relations comptées. */
export interface CartoMatrixData {
  groupes: CartoTreeTag[]
  lignes: (CartoTreeTag & { groupe: number | null })[]
  colonnes: CartoTreeTag[]
  cases: { ligne: number; colonne: number; relations: (CartoTreeTag & { label: string })[] }[]
  tronque: boolean
}

/** Un voisin d'une vue « Sankey » (ticket f92a7f94) : sa valeur (nombre de relations ou
 *  somme d'une propriété) et ses relations, chacune avec sa valeur (null : sans valeur). */
export interface CartoSankeyNode extends Omit<CartoTreeTag, 'valeur'> {
  valeur: number
  relations: (Omit<CartoTreeTag, 'valeur'> & { label: string; valeur: number | null })[]
}

/** Les données d'une vue « Sankey », calculées par le serveur : voisins entrants et
 *  sortants par valeur décroissante ; `critere` : titre de la propriété d'épaisseur (null :
 *  nombre de relations). */
export interface CartoSankeyData {
  centre: CartoTreeTag
  entrants: CartoSankeyNode[]
  sortants: CartoSankeyNode[]
  sans_valeur: number
  critere: string | null
  relation_title: string
}

/** Un objet d'une vue « Voisinage » (ticket f0ac44f6) : son niveau (0 : l'objet de la
 *  fiche). */
export interface CartoNeighbourNode extends Omit<CartoTreeTag, 'valeur'> {
  niveau: number
}

/** Une arête d'une vue « Voisinage » : la relation, son type, sa source et sa cible. */
export interface CartoNeighbourEdge extends Omit<CartoTreeTag, 'valeur'> {
  relation: string
  source: string
  cible: string
  label: string
}

/** Les données d'une vue « Voisinage », calculées par le serveur jusqu'à 3 niveaux ;
 *  `tronque_niveau` : le premier niveau amputé par la troncature à 60 (null : aucun). */
export interface CartoNeighbourhoodData {
  noeuds: CartoNeighbourNode[]
  aretes: CartoNeighbourEdge[]
  relations: { slug: string; title: string }[]
  tronque_niveau: number | null
}

/** Une vue des relations (ticket 9dcdab3d) : son format, son titre, puis les clés propres
 *  au format. */
export interface CartoView {
  format: string
  titre?: string
  [key: string]: unknown
}

/** Une case de relation d'un gabarit (epic bc81f597) : un type de relation et le sens
 *  (l'objet est la source : `sortantes` ; la cible : `entrantes`). */
export interface CartoGabaritCase {
  relation: string
  sens: string
}

/** Un gabarit des producteurs de contenu d'un type (epic bc81f597, ticket 47a22a91) : ce
 *  qui est décoché et retitré ; `vus`, rangé par le serveur, est l'arbre du type au
 *  dernier réglage. */
export interface CartoGabarit {
  nom: string
  proprietes_decochees?: string[]
  relations_decochees?: CartoGabaritCase[]
  titres?: (CartoGabaritCase & { titre: string })[]
  // Lignes au plus par section de relation ; absent : 200 (décision du 11/12/2026).
  plafond_par_section?: number
  // Par case, les propriétés de la relation à ne pas écrire sur les lignes (ticket 6991e1d8).
  proprietes_relation_decochees?: CartoGabaritRelationProperties[]
  vus?: { proprietes: string[]; relations: CartoGabaritCase[]; proprietes_relation?: CartoGabaritRelationProperties[] }
}

/** Des propriétés de la relation d'une case (ticket 6991e1d8). */
export type CartoGabaritRelationProperties = CartoGabaritCase & { proprietes: string[] }

/** L'arbre d'un type (ticket 5e7cb508) : ce qu'un gabarit peut contenir ; sous chaque case,
 *  les propriétés de son type de relation (ticket 6991e1d8). */
export interface CartoGabaritTree {
  proprietes: { nom: string; libelle: string }[]
  relations: (CartoGabaritCase & {
    titre_relation: string
    titre_calcule: string
    proprietes: { nom: string; libelle: string }[]
  })[]
}

/** La taille des blocs d'un treemap (ticket faf9d73f) : le nombre d'objets reliés par une
 *  relation, ou la valeur d'une propriété numérique de l'objet. */
export type CartoTreemapSize =
  | { selon: 'nombre'; relation: string; sens: 'sortantes' | 'entrantes'; objets?: string[] }
  | { selon: 'propriete'; propriete: string }

/** Une relation d'étiquettes d'un arbre : type de relation, sens, filtre par type d'objet. */
export interface CartoTreeLabelSpec {
  relation: string
  sens: 'sortantes' | 'entrantes'
  objets?: string[]
  /** Carte de capacités (ticket 91a0bb9c) : la propriété des objets étiquetés qui
   *  choisit la couleur de leur étiquette. */
  couleur_par?: string
}

/** Les couleurs d'une relation d'étiquettes (ticket 91a0bb9c) : la propriété, son titre,
 *  ses valeurs dans l'ordre des couleurs (celui de son `enum`, sinon alphabétique). */
export interface CartoTagColorScale {
  propriete: string
  titre: string
  valeurs: string[]
  /** Propriété à valeurs ordonnées (un `enum`) : le nombre de ses valeurs, en tête de
   *  `valeurs`, colorées en dégradé. */
  ordinal?: number
}

/** Un objet montré en étiquette sur un nœud d'arbre (ticket 1fb8fac3). */
export interface CartoTreeTag {
  ref: CartoRef
  key: string
  name: string
  type: string
  type_title: string
  documentation: string
  /** La valeur de la propriété `couleur_par` de sa relation, en texte (ticket 91a0bb9c) ;
   *  null : non renseignée ; absente : pas de couleur réglée. */
  valeur?: string | null
}

/** Un nœud de l'arbre d'une présentation, construit par le serveur (ticket 1b8195c5). */
export interface CartoTreeNode {
  ref: CartoRef
  key: string
  name: string
  type: string
  type_title: string
  documentation: string
  /** La relation qui le relie à son parent. */
  relation: CartoRef
  /** Déjà présent plus haut : montré, mais pas déplié. */
  deja_present: boolean
  enfants: CartoTreeNode[]
  /** Par relation d'étiquettes réglée, ses objets rangés par nom (ticket 1fb8fac3). */
  etiquettes?: CartoTreeTag[][]
  /** Treemap (ticket faf9d73f) : la taille du bloc, si un critère est réglé ; null : sans
   *  valeur. */
  taille?: number | null
  /** Treemap (ticket 9c0553e1) : la valeur de `couleur_par`, en texte ; null : sans valeur. */
  valeur?: string | null
}

export interface CartoObjectPresentation extends CartoPresentation {
  relation_title: string
  /** En-têtes des colonnes du tableau, dans leur ordre : titre de la propriété. */
  column_titles?: string[]
  /** L'arbre (format `arbre`) : premier niveau, chaque nœud avec ses enfants. */
  arbre?: { noeuds: CartoTreeNode[]; tronque: boolean }
  /** Le titre de chaque relation d'étiquettes, dans l'ordre du réglage. */
  tree_label_titles?: string[]
  /** Les couleurs de chaque relation d'étiquettes, dans l'ordre du réglage ; null : sans
   *  couleur (carte de capacités, ticket 91a0bb9c). */
  tree_label_colors?: (CartoTagColorScale | null)[]
  /** Treemap : le titre du critère de taille (relation ou propriété). */
  size_title?: string
  /** Treemap : les couleurs des blocs du deuxième niveau (ticket 9c0553e1). */
  node_colors?: CartoTagColorScale
}

/** Une valeur de l'objet dans un référentiel lié : `empty` (rien à vérifier),
 * `found`, `absent` (manque au référentiel, signalé), `broken` (lien cassé). */
export interface CartoObjectReferentielLink {
  referentiel: string
  title: string
  properties: string[]
  value: string | null
  parts: unknown[]
  status: 'empty' | 'found' | 'absent' | 'broken'
}

// --- Liens d'un type vers des référentiels (ticket 43478978) ------------------------------

export interface CartoReferentielInfo {
  name: string
  title: string
  tags: string[]
  key: { name: string; type: string; title: string }[]
  error: string | null
}

export interface CartoReferentielLink {
  referentiel: string
  /** Propriété du type → propriété de la clé du référentiel. */
  proprietes: Record<string, string>
  target: CartoReferentielInfo
  problems: CartoProblem[]
  /** Objets du type dont la valeur manque au référentiel. */
  absent: number
}

export interface CartoTypeLinks {
  slug: string
  path: string
  state: 'created' | 'modified' | null
  links: CartoReferentielLink[]
  problems: CartoProblem[]
  referentiels: CartoReferentielInfo[]
  properties: { name: string; title: string; type: string }[]
  revision?: string | null
}

export interface CartoLinkChoice {
  /** La clé, rangée sous les propriétés du type. */
  value: Record<string, unknown>
  label: string
  hint: string
}

export interface CartoLinkChoices {
  slug: string
  links: {
    referentiel: string
    proprietes: Record<string, string>
    /** Les propriétés du type, dans l'ordre de la clé du référentiel. */
    properties: string[]
    readable: boolean
    /** Ticket 1a0b1abb : contrainte vers un type de la cartographie ou un domaine
     * (`referentiel` porte alors la cible) ; absent : un référentiel. */
    kind?: 'type' | 'domaine'
    title?: string
    /** Ticket 16802124 : le référentiel a un label (`x-label`) ; les choix portent alors le
     *  label en `label` et la clé en `hint`. Absent : serveur d'avant, ou une contrainte. */
    labelled?: boolean
    choices: CartoLinkChoice[]
    truncated: boolean
  }[]
}

export interface CartoObjectBody {
  name: string
  documentation: string
  properties: Record<string, unknown>
}

export interface CartoTypePreview {
  path: string
  yaml: string
  problems: { path: string; code: string; detail: string; field: string }[]
}

// --- Modèles de la cartographie (epic « Cartographie — modèles et vues », ticket 5a05c7bb) ---

export interface CartoProblem {
  path: string
  code: string
  detail: string
  field: string
}

/** L'aperçu de la première vue d'un modèle : cadres en coordonnées absolues et traits. */
export interface CartoModelPreview {
  boxes: { x: number; y: number; l: number; h: number; label: string; kind: 'element' | 'generique' | 'note' | 'cadre' }[]
  links: { x1: number; y1: number; x2: number; y2: number }[]
}

export interface CartoModelSummary {
  slug: string
  id: string
  name: string
  description: string
  path: string
  graphic: string
  rules: string
  /** Le fichier de règles sans son dossier ni son suffixe (`standard`). */
  rules_name: string
  views: { id: string; name: string; viewpoint: string }[]
  elements: number
  relationships: number
  /** La maquette (ticket 4a43e2d2) : éléments génériques et liens dessinés seulement. */
  generics?: { elements: number; links: number }
  /** Les clés retenues (objets puis relations), telles que le modèle les écrit. */
  keys: string[]
  /** Les mêmes, en `type/CLÉ` lus par les documents du modèle, pour « contient l'objet »
   *  (bug 3b52c6c7) ; une clé sans document lisible n'y est pas. */
  refs: CartoRef[]
  /** Documents chargés sans objet retenu : le modèle est à nettoyer. */
  unused_documents: number
  errors: number
  preview: CartoModelPreview
  dates: CartoDates | null
  state: 'created' | 'modified' | null
  /** Le domaine de la cartographie où il est rangé (slug ; null : sans domaine), enabler c3d55735. */
  domain?: string | null
}

/** Un outil de la boîte à outils du diagramme (contrat d'urban-archimate). */
export interface CartoTool {
  cle: string
  libelle: string
  icone?: string
  /** L'outil « élément générique » d'un type (maquette, ticket 4a43e2d2) : le composant le
   * pose lui-même, sans délégué, sous le nom `libelle`. */
  generique?: { type: string; archimate: string }
}

export interface CartoToolGroup {
  id: string
  libelle?: string
  outils: CartoTool[]
}

/** Ce que rend le délégué de pose (contrat d'urban-archimate : `DropResult`). */
export interface CartoDropResult {
  objet: { chemin: string; data: Record<string, unknown> }
  schemaType?: { chemin: string; data: Record<string, unknown> }
  regles?: Record<string, unknown>
}

/** Ce que rend le serveur au collage (ticket 5c7290d2) : chaque objet accepté ou refusé
 * porte l'identifiant demandé (`ref`) ; une raison de refus est un code, traduit par l'écran. */
export interface CartoPasteAnswer {
  objects: { ref: CartoRef; chemin: string; data: Record<string, unknown> }[]
  schemas: { chemin: string; data: Record<string, unknown> }[]
  rules: { elements: Record<string, unknown>[]; relationships: Record<string, unknown>[] }
  refused: { ref: CartoRef; code: 'object_not_found' | 'viewpoint_forbidden'; point_de_vue?: string }[]
}

export interface CartoModelBody {
  label: string
  slug: string
  description: string
  rules: string
  view: string
  viewpoint: string
  /** Le domaine où ranger l'élément, dans la même écriture que sa création (facultatif). */
  domain?: string | null
}

// --- Processus BPMN de la cartographie (epic « Cartographie — processus BPMN », 7e061c3e) ---

/** Un objet de la cartographie tel que le voit l'éditeur BPMN (`ReferencedObject`). */
/** Le serveur de mail Listmonk (ticket 97b00ec2) : jamais la valeur du secret. */
export interface MailServer {
  enabled: boolean
  url: string
  secret_slug: string | null
  from_email: string
  from_name: string
  secrets: { slug: string; label: string }[]
  templates: { expected: number; synced: { message: string; language: string; synced_at: string }[] }
}

/** Où en est un modèle de message dans Listmonk : poussé et inchangé depuis (`synced`),
 *  poussé mais changé depuis (`outdated`), jamais poussé (`missing`). */
export type MailTemplateState = 'synced' | 'outdated' | 'missing'

/** Les modèles de messages (modèles de messages : aperçu) : chaque message et ses langues. */
export interface MailTemplateList {
  messages: {
    message: string
    templates: { language: string; state: MailTemplateState; synced_at: string | null }[]
  }[]
}

/** Un modèle : tel qu'il est poussé dans Listmonk (`name`, `subject`, `body` avec ses
 *  variables) et tel que le destinataire le verra (`preview`, valeurs d'exemple). */
export interface MailTemplateDetail {
  message: string
  language: string
  name: string
  subject: string
  body: string
  state: MailTemplateState
  synced_at: string | null
  preview: { subject: string; html: string }
}

/** Un compagnon du catalogue tel que le voit le back-office (ticket b4ebfb45). */
export interface CompanionAdmin {
  id: string
  label: string
  app_requires: string[]
  accepted: boolean
  client_id: string
  /** Slug du secret de l'application OAuth : jamais sa valeur. */
  secret_slug: string | null
  /** Champs manquants pour accepter (clés `fields.*`) ; vide : réglage complet. */
  missing: string[]
  callback_url: string
  /** Délai sans activité après lequel une réponse est interrompue (ticket b44dd67c). */
  turn_idle_minutes: number
  /** Messages qui peuvent attendre leur tour pendant une réponse (ticket b44dd67c). */
  queue_max: number
}

/** Bornes d'un réglage numérique, données par le serveur qui les fait respecter. */
export interface CompanionBounds {
  min: number
  max: number
  default: number
}

export interface CompanionsAdmin {
  companions: CompanionAdmin[]
  secrets: { slug: string; label: string }[]
  secret_category: string
  turn_bounds: { turn_idle_minutes: CompanionBounds; queue_max: CompanionBounds }
}

/** Un rôle d'agent du catalogue (ticket 35bdf5ea) : un libellé, une description courte
 * et des consignes (Markdown) données au compagnon au démarrage de sa session. */
export interface CompanionRole {
  id: string
  label: string
  description: string
  instructions: string
  /** Nombre d'utilisateurs qui ont choisi ce rôle. */
  users: number
  created_at: string
  updated_at: string
}

export interface CompanionRoleInput {
  label: string
  description: string
  instructions: string
}

export interface CompanionRolesAdmin {
  roles: CompanionRole[]
  /** Longueurs maximales de saisie, en caractères. */
  limits: { label: number; description: number; instructions: number }
}

/** Une connexion de modèles (ticket 4c851115) : ce que les moteurs Claude et « OpenAI et
 * compatibles » utiliseront pour parler à un modèle. La clé commune n'est jamais rendue :
 * l'écran sait seulement qu'il y en a une (`has_key`). */
export interface CompanionConnection {
  id: string
  label: string
  protocol: CompanionConnectionProtocol
  base_url: string
  has_key: boolean
  personal_keys: boolean
  /** Modèles autorisés pour la clé commune ; vide : tous. */
  models: string[]
  /** Nom de l'en-tête d'identité envoyé à la passerelle ; vide : aucun. */
  identity_header: string
  portal_url: string
  created_at: string
  updated_at: string
  /** Règles de choix qui la citent (ticket ecde63ad) ; role_id null : celle de tout le monde.
   * Nommées par la confirmation de suppression, puisque la connexion en sortira. */
  rules?: { role_id: string | null; role_label: string | null }[]
}

/** Une connexion citée par une règle de choix (ticket ecde63ad) ; models null : tous. */
export interface CompanionChoiceRuleConnection {
  connection_id: string
  label: string
  models: string[] | null
}

/** Une règle de choix du moteur : pour tout le monde (role_id null) ou pour un rôle d'agent. */
export interface CompanionChoiceRule {
  id: string
  role_id: string | null
  role_label: string | null
  copilot: boolean
  connections: CompanionChoiceRuleConnection[]
  updated_at: string
}

export interface CompanionChoiceRulesAdmin {
  rules: CompanionChoiceRule[]
  roles: { id: string; label: string }[]
  connections: {
    id: string
    label: string
    protocol: CompanionConnectionProtocol
    models: string[]
    personal_keys: boolean
    has_key: boolean
  }[]
  limits: { model: number; models: number }
}

export interface CompanionChoiceRuleInput {
  role_id: string | null
  copilot: boolean
  connections: { connection_id: string; models: string[] | null }[]
}

export type CompanionConnectionProtocol = 'anthropic' | 'openai'

export interface CompanionConnectionInput {
  label: string
  protocol: CompanionConnectionProtocol
  base_url: string
  /** Une nouvelle clé commune ; absente : celle en place est gardée. */
  key?: string
  /** Retirer la clé commune en place. */
  remove_key?: boolean
  personal_keys: boolean
  models: string[]
  identity_header: string
  portal_url: string
}

export interface CompanionConnectionsAdmin {
  connections: CompanionConnection[]
  protocols: CompanionConnectionProtocol[]
  /** Longueurs et nombres maximaux de saisie. */
  limits: { label: number; url: number; key: number; model: number; models: number; header: number }
}

/** Un modèle annoncé par une connexion (`GET /v1/models`, bouton « Tester »). */
export interface AnnouncedModel {
  id: string
  /** Le nom affiché par le fournisseur (Anthropic) ; vide sinon. */
  display_name: string
}

export interface CompanionConnectionProbe {
  protocol: CompanionConnectionProtocol
  base_url: string
  /** La clé saisie ; absente : la clé commune enregistrée de `connection_id`. */
  key?: string
  connection_id?: string
}

/** Un compagnon accepté, proposé à la personne connectée. */
/** Page « À propos » : l'origine de l'image du serveur (vide hors image). */
export interface AboutInfo {
  branch: string
  commit: string
  /** Date de construction de l'image, ISO 8601 UTC. */
  built_at: string
  repository_url: string
}

export interface CompanionAvailable {
  id: string
  label: string
  linked: boolean
  /** Vrai : se choisit par une connexion et un modèle (Claude, ticket 9ab86ed6), sans compte à relier. */
  connection_engine?: boolean
  /** Longueur maximale d'un message : au-delà, refusé (jamais tronqué). */
  max_chars: number
  /** Taille cumulée maximale des fichiers joints à un message, en octets (page Paramètres). */
  max_attachment_bytes: number
  /** Nombre maximal de fichiers joints à un message. */
  max_attachments: number
  /** Durée de conservation des échanges au journal, en jours (mention du volet). */
  journal_days?: number
}

/** Un tour du journal des échanges avec le compagnon (08/12/2026), en résumé. */
export interface CompanionJournalTurn {
  turn_id: string
  // L'adresse figée au journal quand le compte a été supprimé depuis (ticket 5f912462).
  email: string
  account_deleted: boolean
  companion_id: string
  started_at: string
  message: string
  tool_calls: number
  errors: number
  duration_ms: number | null
  answered: boolean
}

/** Un événement d'un tour : le message, un appel d'outil ou la réponse. */
export interface CompanionJournalEvent {
  kind: 'user' | 'tool' | 'assistant'
  at: string
  content?: string
  context?: Record<string, unknown> | null
  attachments?: { name: string; size: number }[]
  prompt?: string | null
  tool?: string
  arguments?: Record<string, unknown>
  result?: string
  outcome?: string
  tools?: { tool: string; success: boolean }[]
  error?: string | null
  duration_ms?: number | null
}

export interface CompanionJournalFilter {
  email?: string
  text?: string
  errors?: boolean
}

function journalQuery(f: CompanionJournalFilter, extra: Record<string, string> = {}): string {
  const params = new URLSearchParams(extra)
  if (f.email) params.set('email', f.email)
  if (f.text) params.set('text', f.text)
  if (f.errors) params.set('errors', 'true')
  const query = params.toString()
  return query ? `?${query}` : ''
}

/** Ma liaison à un compagnon accepté (ticket 97a9e0c6) : jamais le jeton. */
export interface MyCompanion {
  id: string
  label: string
  /** Faux : aucun compte à relier (Claude, ticket 9ab86ed6), seulement un profil à accorder. */
  needs_account?: boolean
  linked: boolean
  provider_login: string
  agent_profile_id: string | null
}

export interface MyCompanions {
  companions: MyCompanion[]
  agent_profiles: UsableAgentProfile[]
}

/** Une option du sélecteur du volet (ticket 9ab86ed6) : Copilot, ou une connexion de modèles. */
export interface CompanionEngineOption {
  companion_id: string
  label: string
  /** Absent pour Copilot. */
  connection_id?: string
  personal_key?: boolean
  /** Modèles autorisés ; null : tous ceux que la connexion annonce (à lire à part). */
  models?: string[] | null
}

/** Le moteur choisi par la personne connectée (jamais une clé). */
export interface CompanionEngineChoice {
  choice: { companion_id: string; connection_id: string | null; model: string } | null
  /** Faux : le choix enregistré n'est plus proposé (connexion supprimée, modèle retiré). */
  valid: boolean
  options: CompanionEngineOption[]
  // Effets des règles de choix de l'administrateur (ticket ecde63ad), jamais leur contenu.
  // Facultatifs pour l'écran : absents, rien n'est restreint ni imposé.
  /** Le choix d'avant n'est plus permis : la conversation sera ou a été vidée. */
  stale?: boolean
  /** La règle qui s'applique à la personne ; null : aucune. */
  rule?: 'everyone' | 'role' | null
  /** Le seul choix possible, imposé : le volet l'affiche sans sélecteur et l'enregistre. */
  imposed?: CompanionImposedChoice | null
  /** Moteurs acceptés mais non permis par la règle (Copilot) : le volet ne les prend pas. */
  forbidden_companions?: string[]
  /** Connexions permises sans clé commune où la personne doit mettre sa clé. */
  personal_needed?: { connection_id: string; label: string }[]
  /** Aucun moteur permis : le volet dit de voir l'administrateur. */
  none_permitted?: boolean
}

export interface CompanionImposedChoice {
  companion_id: string
  connection_id: string | null
  model: string
  label: string
}

export interface CompanionEngineChoiceInput {
  companion_id: string
  connection_id?: string | null
  model?: string
}

/** Un rôle du catalogue, tel que le voit l'utilisateur qui choisit le sien (ticket 89ec7140). */
export interface CompanionRoleChoice {
  id: string
  label: string
  description: string
  /** Consignes du rôle (Markdown) : montrées en lecture seule, jamais modifiables ici. */
  instructions: string
}

/** Ma personnalisation du compagnon (ticket 89ec7140) : le rôle choisi et mes consignes. */
export interface CompanionPersonalization {
  /** Null : aucun rôle (jamais choisi, ou supprimé par un administrateur). */
  role_id: string | null
  personal_instructions: string
  roles: CompanionRoleChoice[]
  /** Longueur maximale de mes consignes, en caractères. */
  limits: { personal_instructions: number }
  /** Skills publiques que j'ai cochées (ticket e79a0079) : mon compagnon les reçoit à sa prochaine session. */
  skill_ids: string[]
  /** Le catalogue des skills publiques où cocher. */
  skills: CompanionSkillChoice[]
}

/** Ce que j'enregistre de ma personnalisation : un champ absent reste tel qu'il est. */
export interface CompanionPersonalizationInput {
  role_id?: string | null
  personal_instructions?: string
  /** La liste complète des skills cochées (ticket e79a0079). */
  skill_ids?: string[]
}

/** Une skill publique, telle que la voit l'utilisateur qui coche les siennes (ticket e79a0079). */
export interface CompanionSkillChoice {
  id: string
  name: string
  description: string
}

/** Le contenu d'une skill (format Agent Skills : un `SKILL.md`) : un nom en minuscules,
 * chiffres et tirets, une description qui dit quand l'utiliser, et ses instructions. */
export interface CompanionSkillInput {
  name: string
  description: string
  instructions: string
}

/** Une skill du catalogue, ou une proposition à valider, vue du back-office (ticket e79a0079). */
export interface CompanionSkill extends CompanionSkillInput {
  id: string
  /** « public » : au catalogue ; « pending » : proposition qui attend l'administrateur. */
  status: 'public' | 'pending'
  /** La personne qui l'a proposée ; vide : créée par un administrateur, ou compte supprimé. */
  author: string
  /** Nombre d'utilisateurs qui ont coché cette skill. */
  users: number
  /** À renvoyer avec la décision : on ne décide pas d'un texte modifié depuis sa lecture. */
  revision: number
  created_at: string
  updated_at: string
}

export interface CompanionSkillsAdmin {
  skills: CompanionSkill[]
  proposals: CompanionSkill[]
  /** Longueurs maximales de saisie, en caractères. */
  limits: { name: number; description: number; instructions: number; reason: number }
}

/** Une source d'import des rôles et skills du compagnon : l'URL d'une table des matières
 * (`toc.yml`) sur un dépôt, et la langue des fichiers à y lire. */
export interface CompanionImportSource {
  id: string
  url: string
  /** Langue des fichiers lus dans la TOC : « fr-fr », « en-us »… */
  language: string
  created_at: string
}

export interface CompanionImportSourceInput {
  url: string
  language: string
}

export interface CompanionImportSources {
  sources: CompanionImportSource[]
  /** Langues proposées à la saisie. */
  languages: string[]
  /** Longueur maximale de l'URL, en caractères. */
  limits: { url: number }
}

/** Ce qui empêche de lire une source ou une entrée : un code d'erreur et son détail. */
export interface CompanionImportProblem {
  code: string
  detail: string
}

/** Une entrée d'une TOC, lue dans la langue de sa source et prête à être créée. */
export interface CompanionImportCandidate {
  source_id: string
  /** Le nom de son dossier dans la TOC. */
  entry: string
  file_url: string
  /** Libellé d'un rôle, nom d'une skill. */
  name: string
  description: string
  instructions: string
  /** Le nom existe déjà au catalogue : grisée, elle ne s'importe pas. */
  exists: boolean
  /** Ce que la saisie refuserait (clés `fields.<code>`). */
  fields: string[]
  problem: CompanionImportProblem | null
  importable: boolean
}

/** Toutes les sources lues, et leurs entrées d'une sorte (rôles ou skills). */
export interface CompanionImportReading {
  sources: (CompanionImportSource & { problem: CompanionImportProblem | null })[]
  candidates: CompanionImportCandidate[]
}

export interface CompanionSkillDecision {
  accepted: boolean
  revision: number
  /** Motif d'un refus, montré à l'auteur ; facultatif. */
  reason?: string
}

/** Une skill que j'ai proposée à l'administrateur, et son état (ticket e79a0079). */
export interface CompanionSkillProposal extends CompanionSkillInput {
  id: string
  /** « validated » : elle est au catalogue, publique pour tous. */
  status: 'pending' | 'validated' | 'refused'
  refusal_reason: string
  updated_at: string
}

export interface CompanionSkillProposals {
  proposals: CompanionSkillProposal[]
  /** Longueurs maximales de saisie, et nombre de propositions non validées que je peux garder. */
  limits: { name: number; description: number; instructions: number; proposals: number }
}

// --- MCP supplémentaires des compagnons (ticket e1c4c9ae) -----------------------------------
// Un MCP distant (une URL HTTPS, rien d'autre) proposé par un utilisateur, validé par
// l'administrateur pour tout le monde, puis activé par chacun avec son propre accès. Le
// jeton d'un accès n'est jamais rendu : l'API ne donne que son état.

export type CompanionMcpStatus = 'pending' | 'validated' | 'refused'

/** Un outil autorisé par l'administrateur ; `read_only` : il part sans confirmation. */
export interface CompanionMcpTool {
  name: string
  read_only: boolean
  /** Le serveur a changé l'outil (description ou schéma) depuis sa validation : il n'est
   * plus branché tant que l'administrateur ne l'a pas enregistré à nouveau. */
  suspended?: boolean
}

/** Longueurs et nombres maximaux de saisie. */
export interface CompanionMcpLimits {
  label: number
  url: number
  reason: number
  token: number
  proposals: number
  tools: number
  client_id?: number
}

/** Une ligne du back-office : proposition, refus, ou entrée du catalogue. */
export interface CompanionMcpServer {
  id: string
  label: string
  url: string
  status: CompanionMcpStatus
  refusal_reason: string
  /** Qui a proposé (« » : compte supprimé). */
  proposed_by: string
  proposed_at: string
  decided_at: string | null
  /** Serveur ouvert : il ne demande aucun accès personnel. */
  open_access: boolean
  /** L'application OAuth enregistrée chez l'éditeur (« » : aucune) et le slug du secret
   * de l'administrateur qui porte son secret — jamais le secret lui-même. */
  oauth_client_id?: string
  oauth_secret_slug?: string | null
  /** Un enregistrement automatique a été obtenu auprès de l'éditeur. */
  oauth_registered?: boolean
  tools: CompanionMcpTool[]
  /** Modes d'accès (ticket 21ea221f) : individuel, global, ou les deux. Absents (ancien
   * serveur) : individuel seul. */
  individual_access?: boolean
  global_access?: boolean
  /** Les outils permis de l'accès global (`tools` : ceux de l'accès individuel). */
  global_tools?: CompanionMcpTool[]
  /** L'accès global fourni : son genre et son état, jamais le secret. */
  global?: CompanionMcpGlobalAccess
  /** Nombre d'utilisateurs qui ont activé ce MCP. */
  users: number
  /** Son nom dans les sessions et les journaux. */
  session_name: string
}

export type CompanionMcpAccessMode = 'individual' | 'global'

/** L'accès global d'un MCP vu par l'administrateur : `kind` « » quand rien n'est fourni. */
export interface CompanionMcpGlobalAccess {
  kind: '' | 'token' | 'oauth'
  state: 'none' | 'open' | 'unchecked' | 'ok' | 'refused' | 'expired' | 'unreachable'
  checked_at: string | null
}

export interface CompanionMcpAdmin {
  servers: CompanionMcpServer[]
  limits: CompanionMcpLimits
  /** L'adresse de retour OAuth d'Ossie-studio, à déclarer chez l'éditeur. */
  callback_url?: string
  /** Les secrets de l'administrateur qui peuvent porter le secret d'une application. */
  oauth_secrets?: { slug: string; label: string }[]
}

/** Les réglages d'une entrée ; l'application OAuth absente reste inchangée. */
export interface CompanionMcpSettings {
  label: string
  open_access: boolean
  oauth_client_id?: string
  oauth_secret_slug?: string
}

/** Un outil que le serveur expose, lu à la demande de l'administrateur. */
export interface CompanionMcpRemoteTool {
  name: string
  description: string
  /** Ce que dit le serveur : une indication, que l'administrateur confirme ou non. */
  read_only_hint: boolean
  allowed: boolean
  read_only: boolean
  /** Permis, mais différent de la version validée : enregistrer valide celle-ci. */
  changed?: boolean
}

export interface CompanionMcpToolListing {
  tools: CompanionMcpRemoteTool[]
  /** Outils cochés que le serveur n'expose plus. */
  missing: string[]
  /** Outils au nom inutilisable, non proposés. */
  ignored: number
  truncated: boolean
}

export type CompanionMcpAccessState =
  | 'open'
  | 'none'
  | 'missing'
  | 'unchecked'
  | 'ok'
  | 'refused'
  | 'expired'
  | 'unreachable'

export interface CompanionMcpSecretChoice {
  slug: string
  label: string
  /** Vrai : un secret à moi ; faux : partagé par l'administrateur. */
  mine: boolean
}

/** Mon accès à un MCP du catalogue : son état, jamais le jeton. */
export interface CompanionMcpAccess {
  state: CompanionMcpAccessState
  kind: '' | 'token' | 'oauth'
  secret: CompanionMcpSecretChoice | null
  checked_at: string | null
}

/** Une entrée du catalogue, et ce que j'en ai fait. */
export interface CompanionMcpEntry {
  id: string
  label: string
  url: string
  tools: CompanionMcpTool[]
  open: boolean
  /** Allumé pour moi : mon choix, ou — jamais choisi — l'accès global. */
  enabled: boolean
  access: CompanionMcpAccess
  /** Ticket 21ea221f. Je peux brancher mon accès individuel (absent : oui). */
  individual?: boolean
  /** L'accès global fourni par l'administrateur, s'il y en a un : son état pour moi et
   * ses outils ; jamais rien du secret. */
  global?: { state: 'ok' | 'unchecked' | 'unavailable'; tools: CompanionMcpTool[] } | null
  /** L'accès que ma prochaine session essaiera d'abord. */
  uses?: CompanionMcpAccessMode | null
}

/** Une de mes propositions : en attente, ou refusée avec son motif. */
export interface CompanionMcpProposal {
  id: string
  label: string
  url: string
  status: CompanionMcpStatus
  refusal_reason: string
  proposed_at: string
}

export interface MyCompanionMcp {
  catalog: CompanionMcpEntry[]
  proposals: CompanionMcpProposal[]
  /** Les jetons que je peux brancher : les miens et ceux que l'administrateur partage. */
  secrets: CompanionMcpSecretChoice[]
  limits: CompanionMcpLimits
}

/** La demande de confirmation d'un appel à un MCP supplémentaire porte son libellé. */
export interface CompanionEvent {
  server?: string
}

const COMPANION_MCP_ADMIN = '/api/admin/companion-mcp'
const COMPANION_MCP_MINE = '/api/me/companion-mcp'

/** Routes des MCP supplémentaires. Celles de `mine…` n'agissent que pour moi : elles
 * ne prennent jamais l'identifiant d'un utilisateur. */
export const companionMcpApi = {
  admin: () => apiFetch<CompanionMcpAdmin>(COMPANION_MCP_ADMIN),
  add: (body: { label: string; url: string }) =>
    apiFetch<CompanionMcpServer>(COMPANION_MCP_ADMIN, { method: 'POST', body: JSON.stringify(body) }),
  update: (id: string, body: CompanionMcpSettings) =>
    apiFetch<CompanionMcpServer>(`${COMPANION_MCP_ADMIN}/${encodeURIComponent(id)}`, {
      method: 'PUT',
      body: JSON.stringify(body),
    }),
  decide: (id: string, decision: 'validate' | 'refuse', reason = '') =>
    apiFetch<CompanionMcpServer>(`${COMPANION_MCP_ADMIN}/${encodeURIComponent(id)}/decision`, {
      method: 'PUT',
      body: JSON.stringify({ decision, reason }),
    }),
  // Le mode n'est envoyé que pour l'accès global : sans lui, le serveur comprend
  // l'individuel, comme avant le ticket 21ea221f.
  readTools: (id: string, mode: CompanionMcpAccessMode = 'individual') =>
    apiFetch<CompanionMcpToolListing>(
      `${COMPANION_MCP_ADMIN}/${encodeURIComponent(id)}/tools/read${mode === 'global' ? '?mode=global' : ''}`,
      { method: 'POST' },
    ),
  setTools: (id: string, tools: CompanionMcpTool[], mode: CompanionMcpAccessMode = 'individual') =>
    apiFetch<CompanionMcpServer>(`${COMPANION_MCP_ADMIN}/${encodeURIComponent(id)}/tools`, {
      method: 'PUT',
      body: JSON.stringify(mode === 'global' ? { tools, mode } : { tools }),
    }),
  /** Accès individuel, global, ou les deux (au moins un). */
  setModes: (id: string, modes: { individual: boolean; global: boolean }) =>
    apiFetch<CompanionMcpServer>(`${COMPANION_MCP_ADMIN}/${encodeURIComponent(id)}/modes`, {
      method: 'PUT',
      body: JSON.stringify(modes),
    }),
  /** Le jeton de l'accès global : saisi une fois, jamais rendu. */
  setGlobalToken: (id: string, token: string) =>
    apiFetch<CompanionMcpServer>(`${COMPANION_MCP_ADMIN}/${encodeURIComponent(id)}/global/token`, {
      method: 'PUT',
      body: JSON.stringify({ token }),
    }),
  removeGlobal: (id: string) =>
    apiFetch<CompanionMcpServer>(`${COMPANION_MCP_ADMIN}/${encodeURIComponent(id)}/global`, {
      method: 'DELETE',
    }),
  checkGlobal: (id: string) =>
    apiFetch<CompanionMcpServer>(`${COMPANION_MCP_ADMIN}/${encodeURIComponent(id)}/global/check`, {
      method: 'POST',
    }),
  /** L'accès global par OAuth, avec le compte que l'administrateur choisit chez l'éditeur. */
  globalOAuthStart: (id: string) =>
    apiFetch<{ url: string }>(`${COMPANION_MCP_ADMIN}/${encodeURIComponent(id)}/global/oauth/start`, {
      method: 'POST',
    }),
  remove: (id: string) =>
    apiFetch<{ ok: boolean; users: number }>(`${COMPANION_MCP_ADMIN}/${encodeURIComponent(id)}`, {
      method: 'DELETE',
    }),
  mine: () => apiFetch<MyCompanionMcp>(COMPANION_MCP_MINE),
  propose: (body: { label: string; url: string }) =>
    apiFetch<MyCompanionMcp>(`${COMPANION_MCP_MINE}/proposals`, { method: 'POST', body: JSON.stringify(body) }),
  withdraw: (id: string) =>
    apiFetch<MyCompanionMcp>(`${COMPANION_MCP_MINE}/proposals/${encodeURIComponent(id)}`, { method: 'DELETE' }),
  setEnabled: (id: string, enabled: boolean) =>
    apiFetch<MyCompanionMcp>(`${COMPANION_MCP_MINE}/servers/${encodeURIComponent(id)}/activation`, {
      method: 'PUT',
      body: JSON.stringify({ enabled }),
    }),
  chooseAccess: (id: string, secretSlug: string) =>
    apiFetch<MyCompanionMcp>(`${COMPANION_MCP_MINE}/servers/${encodeURIComponent(id)}/access`, {
      method: 'PUT',
      body: JSON.stringify({ secret_slug: secretSlug }),
    }),
  enterToken: (id: string, token: string) =>
    apiFetch<MyCompanionMcp>(`${COMPANION_MCP_MINE}/servers/${encodeURIComponent(id)}/access/token`, {
      method: 'POST',
      body: JSON.stringify({ token }),
    }),
  removeAccess: (id: string) =>
    apiFetch<MyCompanionMcp>(`${COMPANION_MCP_MINE}/servers/${encodeURIComponent(id)}/access`, {
      method: 'DELETE',
    }),
  checkAccess: (id: string) =>
    apiFetch<MyCompanionMcp>(`${COMPANION_MCP_MINE}/servers/${encodeURIComponent(id)}/check`, {
      method: 'POST',
    }),
  /** « Se connecter » (OAuth) : rend l'adresse, chez l'éditeur, où envoyer le
   * navigateur ; `returnTo` : la page où revenir ensuite. */
  oauthStart: (id: string, returnTo: 'personalization' | 'admin') =>
    apiFetch<{ url: string }>(`${COMPANION_MCP_MINE}/servers/${encodeURIComponent(id)}/oauth/start`, {
      method: 'POST',
      body: JSON.stringify({ return_to: returnTo }),
    }),
}

/** Un message de la conversation stockée (ticket 39c6c26c). */
export interface CompanionMessage {
  id: number
  role: 'user' | 'assistant'
  content: string
  tools: { tool: string; success: boolean }[]
  error: string | null
  created_at: string
  /** Fichiers joints au message de la personne : nom et taille (le contenu n'est pas gardé). */
  attachments?: CompanionAttachmentInfo[]
  /** Jamais envoyé au moteur (refusé, retiré de la file, abandonné : ticket b44dd67c) :
   * montré avec son erreur, jamais rejoué au compagnon. */
  unsent?: boolean
}

/** Un fichier joint, tel que la conversation le montre. */
export interface CompanionAttachmentInfo {
  name: string
  size: number
}

/** Un fichier joint à un message, lu par le navigateur : du texte, ou un .pptx en
 * base64 dont le serveur tire le texte (08/12/2026). */
export interface CompanionAttachment {
  name: string
  content: string
  encoding?: 'text' | 'base64'
}

/** Un fragment de la réponse, reçu au fil de l'eau (SSE). Un message envoyé pendant
 * que le compagnon répond (ticket b44dd67c) reçoit d'abord `queued` (son rang dans la
 * file), puis `started` quand son tour commence : deux événements sans numéro. */
export interface CompanionEvent {
  type:
    | 'delta'
    | 'message'
    | 'tool_start'
    | 'tool_end'
    | 'confirm'
    | 'confirmed'
    | 'error'
    | 'done'
    | 'queued'
    | 'started'
  text?: string
  tool?: string
  tool_call_id?: string
  success?: boolean
  code?: string
  /** Demande de confirmation d'une écriture (ticket 33ce53bb). */
  arguments?: Record<string, unknown>
  destructive?: boolean
  /** Numéro du fragment dans le tour : la reprise après coupure part du suivant. */
  seq?: number
  /** `queued` : le rang du message dans la file, 1 pour le prochain à partir. */
  position?: number
  /** `confirm` : l'écriture vise cet espace, autre que celui de la conversation (ticket
   * b8198b6f). */
  other_space?: CompanionOtherSpace
}

/** Un espace que la personne voit, visé par une écriture faite depuis un autre. */
export interface CompanionOtherSpace {
  slug: string
  name: string
}

/** La conversation d'un espace (ticket b8198b6f). */
export interface CompanionConversation {
  messages: CompanionMessage[]
  /** La personne en a une autre, dans un autre espace ou avec un autre compagnon : changer
   * de moteur ou de modèle les efface toutes. */
  other_conversations?: boolean
}

/** Ce que la personne regarde quand elle écrit : l'écran, et l'objet sélectionné s'il y en a un. */
export interface CompanionContext {
  screen: string
  object?: { type: string; key: string }
  /** L'espace regardé (absent du chemin des pages). */
  space_id?: string
}

function companionConversationUrl(id: string, spaceId: string | null): string {
  const space = spaceId === null ? '' : `?space_id=${encodeURIComponent(spaceId)}`
  return `/api/companions/${encodeURIComponent(id)}/conversation${space}`
}

/** Envoie un message et rend la réponse fragment par fragment. Un refus avant la
 * réponse (compte non relié, compagnon refusé…) lève `ApiRequestError` comme
 * `apiFetch`. Hors TanStack Query par nature (flux) : appelé depuis une mutation.
 * Une réponse illisible (page HTML 504 du proxy) ou perdue (coupure réseau, avant ou
 * pendant le flux) lève les mêmes erreurs nommées qu'`apiFetch` (ticket 00e3c301) :
 * le tour a pu aller au bout côté serveur, qui le stocke même interrompu.
 * `onArrived` : appelé dès la réponse du serveur, avant son flux. Le message est alors
 * accepté (tour lancé ou mis en attente) ou refusé (ticket b44dd67c). */
async function streamCompanionMessage(
  id: string,
  body: { text: string; context?: CompanionContext; attachments?: CompanionAttachment[]; client_turn_id?: string },
  onEvent: (event: CompanionEvent) => void,
  onArrived?: () => void,
): Promise<void> {
  const response = await send(`/api/companions/${encodeURIComponent(id)}/messages`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
  })
  onArrived?.()
  await readEvents(response, onEvent)
}

/** La suite du dernier tour à partir du fragment `after` (08/12/2026) : le navigateur
 * revenu après une coupure reçoit les fragments manqués, puis le direct. Avec
 * `clientTurnId` (ticket b44dd67c) : la suite du tour envoyé sous cet identifiant, même
 * s'il attend encore son tour. */
async function streamCompanionTurn(
  id: string,
  after: number,
  onEvent: (event: CompanionEvent) => void,
  clientTurnId?: string,
): Promise<void> {
  const target = clientTurnId ? `&client_turn_id=${encodeURIComponent(clientTurnId)}` : ''
  const response = await send(`/api/companions/${encodeURIComponent(id)}/turn/events?after=${after}${target}`, {})
  await readEvents(response, onEvent)
}

async function readEvents(response: Response, onEvent: (event: CompanionEvent) => void): Promise<void> {
  if (!response.ok) throw new ApiRequestError(apiErrorBody(await readJson(response), response.status), response.status)
  if (!response.body) return
  const reader = response.body.pipeThrough(new TextDecoderStream()).getReader()
  let buffer = ''
  for (;;) {
    const { value, done } = await reached(() => reader.read())
    if (done) break
    buffer += value
    let cut = buffer.indexOf('\n\n')
    while (cut >= 0) {
      const line = buffer.slice(0, cut).trim()
      buffer = buffer.slice(cut + 2)
      if (line.startsWith('data: ')) onEvent(parseJson(line.slice(6), response.status) as CompanionEvent)
      cut = buffer.indexOf('\n\n')
    }
  }
}

/** Le dernier tour de la personne avec un compagnon (08/12/2026). Demandé par son
 * identifiant (ticket b44dd67c) : `queued` tant qu'il attend son tour, `unknown` si le
 * serveur ne le connaît pas (jamais arrivé, ou trop ancien). */
export interface CompanionTurnState {
  state: 'idle' | 'running' | 'done' | 'queued' | 'unknown'
  turn_id?: string
  /** L'identifiant donné par le navigateur à l'envoi : il y reconnaît son tour. */
  client_turn_id?: string
  text?: string
  attachments?: { name: string; size: number }[]
  /** L'espace d'où le message a été envoyé (ticket b8198b6f) ; null : aucun. */
  space_id?: string | null
  events?: number
  /** Faux : son tour n'a pas (encore) commencé (en attente, retiré de la file ou refusé). */
  started?: boolean
  /** `queued` : son rang dans la file, 1 pour le prochain à partir. */
  position?: number
  /** Sans identifiant : les messages qui attendent leur tour, le prochain d'abord. */
  queue?: CompanionTurnState[]
}

/** Le paramétrage des inscriptions (ticket 1061cd69). */
export interface SignupSettings {
  signup_enabled: boolean
  profile_id: string | null
  reset_enabled: boolean
  link_minutes: number
  /** Adresse publique (ticket 8d42cd94), en lecture : elle se règle sur la page
   * Paramètres (`/api/public-url`) depuis le 03/12/2026. */
  public_url: string
  public_url_configured: string
  public_url_effective: string
  public_url_source: 'page' | 'config' | 'none'
  profiles: { id: string; name: string; space_writes?: string[] }[]
  offered: { signup: boolean; reset: boolean; suspended: 'mail' | 'profile' | 'url' | null }
}

/** L'adresse publique de l'application (page Paramètres) : celle réglée, celle de la
 * configuration (PUBLIC_BASE_URL), celle qui sert aux liens et d'où elle vient. Jamais
 * relevée dans un en-tête de requête : sans les deux premières, aucune (`none`). */
export interface PublicUrlState {
  public_url: string
  public_url_configured: string
  public_url_effective: string
  public_url_source: 'page' | 'config' | 'none'
}

export interface SignupSettingsBody {
  signup_enabled: boolean
  profile_id: string | null
  reset_enabled: boolean
  link_minutes: number
}

/** Ce qu'une équipe donne sur un espace (epic 0b93ce3a, ticket 462a6bf1). */
export interface TeamSpaceAccess {
  space_id: string
  space: string
  profile: string
}

/** Configuration d'inscription (ticket 572f1c2e) : des domaines (aucun = tout le monde),
 * puis une équipe d'arrivée OU un profil. */
export interface SignupConfig {
  id: string
  domains: string[]
  team_id: string | null
  team_name: string | null
  profile_id: string | null
  profile_name: string | null
  spaces: TeamSpaceAccess[]
}

export interface SignupConfigs {
  configs: SignupConfig[]
  teams: { id: string; name: string; label?: string; spaces: TeamSpaceAccess[] }[]
  profiles: { id: string; name: string; space_writes?: string[] }[]
}

export interface SignupConfigBody {
  domains: string[]
  team_id: string | null
  profile_id: string | null
}

/** Formats d'export d'un diagramme (epic fcb186f5) : genres et versions de chacun. */
/** Page de bienvenue à la première entrée (ticket def81316) : `domain` seulement s'il figure
 * dans une configuration d'inscription ; les espaces réellement ouverts, avec le profil sur chacun. */
export interface WelcomeState {
  show: boolean
  domain: string | null
  spaces: { space_id: string; space: string; profile: string }[]
}

/** Le voisinage exporté : l'objet du centre (`type/CLÉ`), les relations cochées, et le nom
 * de la vue (titre de la fenêtre). */
export interface CartoNeighbourhood {
  objet: string
  relations: string[]
  nom: string
}

export interface DiagramExportFormats {
  formats: Record<string, { genres: string[]; versions: string[] }>
}

/** Un diagramme exporté : le texte, son nom de fichier et ce qui a été sauté. */
export interface DiagramExport {
  text: string
  filename: string
  view?: string
  views?: { id: string; name: string }[]
  nodes: number
  connections: number
  skipped: Record<string, number>
  /** Présent quand le fichier est produit par le composant lui-même (standard d'export des
   * composants urban-*, ticket 13c856d1) : ses compteurs par catégorie remplacent `nodes` et
   * `connections`, et un contenu binaire (PNG) est dans `bytes` — `text` est alors vide. */
  component?: {
    mediaType: string
    bytes?: Uint8Array
    exported: Record<string, number>
    warnings: { code: string; message: string }[]
  }
}

export interface MailServerBody {
  enabled: boolean
  url: string
  secret_slug: string | null
  from_email: string
  from_name: string
}

export interface CartoBpmnObject {
  cle: string
  nom: string
  type: string
}

/** Ce qu'un élément d'un diagramme BPMN ou DMN admet au rattachement (ticket 3a4044cb) :
 *  les types ArchiMate attendus et les types de l'espace bâtis dessus, même sans objet. */
export interface CartoAttachAdmitted {
  archimate: { name: string; label: string }[]
  types: { slug: string; title: string; archimate: string }[]
  /** Tous les objets de la cartographie sont admis (DMN sans restriction, ticket 43d5f5f4). */
  tous?: boolean
}

/** La relation qui manque à un objet posé (l'écran en fait la phrase et l'action). */
export interface CartoBpmnMissing {
  code: 'process_drop_not_linked'
  relation: string
  source: string
  source_name: string
  target: string
  target_name: string
}

/** Ce que rend Ossie quand un objet est posé dans l'éditeur BPMN (ticket 48335b93). */
export interface CartoBpmnDrop {
  nom: string
  type: string
  genre: 'participant' | 'couloir' | 'objet-donnees' | 'stockage-donnees' | 'collaboration'
  membres?: (CartoBpmnObject & { genre: CartoBpmnDrop['genre'] })[]
  avertissement?: CartoBpmnMissing
}

/** L'aperçu du dessin d'un processus : formes (nature simplifiée) et liens (points). */
export interface CartoProcessPreview {
  boxes: { x: number; y: number; l: number; h: number; kind: 'pool' | 'lane' | 'event' | 'gateway' | 'task' | 'data' | 'other'; label: string }[]
  links: { points: number[][] }[]
}

export interface CartoProcessSummary {
  key: string
  name: string
  path: string
  errors: number
  readable: boolean
  /** Le processus métier dont il est le détail ; null : non rattaché. */
  detail_of: { key: string; ref: CartoRef; name: string | null; exists: boolean } | null
  participants: number
  lanes: number
  /** Éléments rattachés à un objet (participants, couloirs, données). */
  attached: number
  /** Noms des participants (piscines), pour le filtre. */
  pools: string[]
  preview: CartoProcessPreview
  dates: CartoDates | null
  state: 'created' | 'modified' | null
  /** Le domaine de la cartographie où il est rangé (slug ; null : sans domaine), enabler c3d55735. */
  domain?: string | null
}

export interface CartoProcessCheck {
  valid: boolean
  error: { code: string; detail?: string } | null
  has_diagram?: boolean
  participants?: number
  lanes?: number
  elements?: number
  flows?: number
  attached?: number
  name?: string
  suggested_key?: string
  preview?: CartoProcessPreview
}

export interface CartoProcessBody {
  key: string
  name: string
  detail_of: string | null
  /** Le domaine où ranger l'élément, dans la même écriture que sa création (facultatif). */
  domain?: string | null
}

// --- Décisions DMN (epic « Cartographie — décisions DMN », ticket c5a78542) ------------------

/** L'aperçu du dessin d'une décision : formes (nature simplifiée) et liens (points). */
export interface CartoDecisionPreview {
  boxes: {
    x: number
    y: number
    l: number
    h: number
    kind: 'decision' | 'input' | 'source' | 'knowledge' | 'service' | 'annotation' | 'other'
    label: string
  }[]
  links: { points: number[][] }[]
}

// Définitions d'entreprise (epic b4ec4298, ticket 2b3be079) : le glossaire métier de
// l'espace, un fichier `definitions/<clé>.yaml` par définition, écrit dans le brouillon.
export interface DefinitionProblem {
  path: string
  code: string
  args: Record<string, string>
}

export interface DefinitionSummary {
  key: string
  term: string
  synonyms: string[]
  /** La valeur du fichier : le slug d'un domaine de la cartographie, ou une valeur écrite
   *  avant le ticket 16148981 (gardée, absente de la cartographie). */
  domain: string
  /** Le domaine de la cartographie désigné (null : vide ou absent de la cartographie). */
  domain_slug: string | null
  /** Ce qui s'affiche : le libellé du domaine (son slug sans `cartographie:read`), sinon
   *  la valeur du fichier. */
  domain_label: string
  owner: string
  /** Début du texte de la définition, sans la syntaxe Markdown. */
  excerpt: string
  path: string
  problems: DefinitionProblem[]
  state: 'created' | 'modified' | null
  /** Filtre `dataset_domain` : les datasets de ce domaine qu'elle cite (ticket 68678a0d). */
  cited_datasets?: string[]
  /** Filtre `asset_source` + `asset_path` : les champs de cet asset qu'elle cite (ticket 68678a0d). */
  cited_fields?: string[]
  /** Ticket 85b7abe2 : la culture du terme (choisie, sinon la langue détectée), la
   *  choisie (null tant que rien n'est choisi : définition d'avant), et la langue détectée
   *  sur le terme et les synonymes de sa culture (ticket 071aa423). */
  culture: string
  culture_chosen: string | null
  culture_detected: DefinitionLanguage
  /** La culture des synonymes qui ne sont pas dans celle du terme, par synonyme. */
  synonym_cultures: Record<string, string>
  /** Faux : la case « pas de pluriel » est cochée. */
  plurals_enabled: boolean
  /** Pluriels calculés par le serveur, à repérer comme des synonymes ; jamais écrits. */
  plurals: string[]
  /** Les termes des cultures et leurs pluriels (ticket 85b7abe2), à repérer après les pluriels. */
  culture_names: string[]
}

/** Les langues que le serveur détecte (ticket 071aa423). */
export type DefinitionLanguage = 'fr' | 'en'

/** Ce que le serveur calcule pendant la saisie d'une définition (tickets 071aa423 et 85b7abe2). */
export interface DefinitionPluralsPreview {
  culture: string
  culture_detected: DefinitionLanguage
  plurals: string[]
}

/** Une définition en cours de saisie, pour l'aperçu des pluriels. */
export interface DefinitionPluralsRequest {
  key: string
  term: string
  synonyms: string[]
  culture: string | null
  synonym_cultures: Record<string, string>
  plurals_enabled: boolean
}

/** Un dataset de domaine cité par une définition (ticket 68678a0d). */
export interface DefinitionDatasetRef {
  domain: string
  dataset: string
}
export interface DefinitionDatasetLink extends DefinitionDatasetRef {
  domain_label: string
  /** Faux : le dataset a disparu ; null : pas le droit de lire les données (`curation:read`). */
  found: boolean | null
}

/** Un champ d'asset cité par une définition : `sources/<source>/assets/<asset>`, propriété `field` (ticket 68678a0d). */
export interface DefinitionFieldRef {
  source: string
  asset: string
  field: string
}
export interface DefinitionFieldLink extends DefinitionFieldRef {
  asset_title: string
  /** Nom métier du champ (vide s'il n'en a pas). */
  field_label: string
  found: boolean | null
}

/** Un objet de la cartographie cité par une définition (ticket 8b25f7c6). */
export interface DefinitionObjectLink {
  /** `type/CLÉ`. */
  ref: string
  type: string
  key: string
  type_title: string
  name: string
  relation: boolean
  /** Faux : l'objet a disparu (supprimé, clé changée) ; null : pas le droit de lire la cartographie. */
  found: boolean | null
}

/** La définition dans une autre culture (ticket 85b7abe2) : le code BCP 47 (`en-GB`), le
 *  terme, sa définition en Markdown et un exemple ; seuls le code et le terme sont obligatoires. */
export interface DefinitionCulture {
  culture: string
  term: string
  text: string
  example: string
}

export interface DefinitionDetail extends DefinitionSummary {
  /** La définition, en Markdown. */
  text: string
  /** Un exemple d'emploi du terme (ticket 85b7abe2). */
  example?: string
  /** Le terme dans d'autres cultures (ticket 85b7abe2), dans l'ordre où elles ont été ajoutées. */
  cultures?: DefinitionCulture[]
  objects: DefinitionObjectLink[]
  datasets: DefinitionDatasetLink[]
  fields: DefinitionFieldLink[]
  /** Les propriétés des types de la cartographie qui y renvoient (ticket 0a62d480) ;
   *  vide sans `cartographie:read`. */
  properties: DefinitionPropertyLink[]
  /** Les valeurs des propriétés ajoutées par le modèle des définitions (ticket 9e8b6b9c). */
  added_properties?: Record<string, unknown>
}

/** Le modèle des définitions (ticket 9e8b6b9c) : les propriétés ajoutées à tout le
 *  glossaire, et leurs réglages (fichier d'extension). */
/** Les cultures gérées par l'application (Réglages, section « Cultures ») : les listes de
 *  cultures du glossaire ne proposent qu'elles ; aucune : toutes. */
export interface ManagedCultures {
  path: string
  cultures: string[]
  /** Les entrées du fichier ignorées à la lecture (écrites à la main). */
  problems: { code: string; args: Record<string, string> }[]
  state: 'created' | 'modified' | 'deleted' | null
  revision?: string | null
}

export interface DefinitionModel {
  path: string
  extend_path: string
  /** Le JSON Schema du modèle ; sans modèle, un objet sans propriété. */
  document: Record<string, unknown>
  yaml: string
  proprietes: Record<string, Record<string, unknown>>
  /** Par propriété, le nombre de définitions qui la renseignent. */
  usage: Record<string, number>
  /** Par propriété, les termes de ces définitions, que nomme la confirmation de « Retirer
   *  aussi les valeurs » (ticket 193337c5). */
  usage_terms?: Record<string, string[]>
  /** Les champs fixes d'une définition, tels que son fichier les écrit. */
  fixed: string[]
  state: 'created' | 'modified' | null
  revision?: string | null
}

/** Une propriété d'un type de la cartographie qui renvoie à une définition (ticket 0a62d480). */
export interface DefinitionPropertyLink {
  type: string
  type_title: string
  property: string
  /** Libellé de la propriété (`title` du schéma), vide s'il n'en a pas. */
  property_title: string
}

/** « Employé dans » (ticket c56a976a) : un objet de la cartographie dont la description
 *  emploie le terme ou un synonyme. */
export interface DefinitionUsageObject {
  /** `type/CLÉ`. */
  ref: string
  type: string
  key: string
  type_title: string
  name: string
  relation: boolean
}

/** « Employé dans » (ticket c56a976a) : un document rédigé d'un contrat dont le texte
 *  emploie le terme ou un synonyme. */
export interface DefinitionUsageDocument {
  contract: string
  contract_name: string
  /** Clé du document dans le contrat. */
  key: string
  subject: string
}

/** Où le terme d'une définition est employé, repéré dans l'index des documents (ticket
 *  c56a976a). null : pas cherché (sans `cartographie:read` ou `contrats:read`, ou
 *  glossaire sans aucun mot à repérer). */
export interface DefinitionUsages {
  objects: DefinitionUsageObject[] | null
  documents: DefinitionUsageDocument[] | null
}

export interface DefinitionFields {
  term: string
  text: string
  synonyms: string[]
  domain: string
  owner: string
  /** Objets de la cartographie concernés, `type/CLÉ` (ticket 8b25f7c6). */
  objects: string[]
  /** Datasets de domaine et champs d'assets (ticket 68678a0d). */
  datasets: DefinitionDatasetRef[]
  fields: DefinitionFieldRef[]
  /** Ticket 85b7abe2 : la culture du terme ; null, la langue détectée s'applique et rien
   *  ne s'écrit (définition d'avant). */
  culture: string | null
  /** La culture des synonymes qui ne sont pas dans celle du terme. */
  synonym_cultures: Record<string, string>
  /** Un exemple d'emploi du terme. */
  example: string
  plurals_enabled: boolean
  /** Le terme dans d'autres cultures (ticket 85b7abe2) ; une liste vide les retire toutes. */
  cultures: DefinitionCulture[]
  /** Les valeurs des propriétés ajoutées (ticket 9e8b6b9c) ; absentes, le serveur garde
   *  celles du fichier. */
  added_properties?: Record<string, unknown>
}

export interface DefinitionList {
  definitions: DefinitionSummary[]
  /** Problèmes des fichiers qui ne se lisent pas comme une définition. */
  problems: DefinitionProblem[]
  /** Les domaines de la cartographie au choix (ticket 16148981), triés par libellé. */
  domains: DefinitionDomainOption[]
  /** Les valeurs de domaine encore portées par des définitions mais absentes de la
   *  cartographie. */
  unknown_domains: string[]
  total: number
}

/** Un domaine de la cartographie proposé pour une définition (ticket 16148981). */
export interface DefinitionDomainOption {
  slug: string
  label: string
}

// Espace Documentation (epic « Documentation » 7609b4d5, ticket ecd59686) : les documents
// de `documentation/` dans la vue de la personne. La nature d'un document : `local`
// (Markdown modifiable), `raw_copy` (copie d'un document de raw, en lecture seule) ou
// `link` (lien externe : un titre et une URL).
export type DocumentationNature = 'local' | 'raw_copy' | 'link'
/** L'état de l'original d'une copie de raw ; `unknown` : raw n'est pas connu, on ne dit rien. */
export type DocumentationOriginState = 'current' | 'changed' | 'missing' | 'unknown'

export interface DocumentationProblem {
  path: string
  code: string
  args: Record<string, unknown>
}

export interface DocumentationOrigin {
  source: string
  /** Chemin du Markdown dans le dépôt de la source, sans `docs/`. */
  path: string
  state: DocumentationOriginState
}

export interface DocumentationDocument {
  /** Chemin depuis `documentation/`, sans extension (`architecture/guide`). */
  id: string
  /** Répertoire du document ; vide à la racine. */
  directory: string
  slug: string
  nature: DocumentationNature
  title: string
  /** Fichier principal dans le dépôt de l'espace. */
  path: string
  files: string[]
  readonly: boolean
  problems: DocumentationProblem[]
  /** Lien externe seulement. */
  url?: string
  /** Copie de raw seulement. */
  origin?: DocumentationOrigin
  /** État dans le brouillon. */
  state: 'created' | 'modified' | null
  /** Document d'un contrat, montré dans un répertoire virtuel (ticket cdebc9cc) : posé
   *  par l'écran, jamais par le serveur. */
  contract?: { key: string; name: string; document: string }
  /** Ligne d'un répertoire thématique (ticket 5c0bd047) : l'élément du thème qu'elle
   *  montre. Posé par l'écran, jamais par le serveur. Pour un élément qui n'est pas un
   *  document, `nature` ne dit rien : lire `natureOf` (`documentation/virtual.ts`). */
  theme?: DocumentationThemeEntry
}

/** Ce que montre une ligne d'un répertoire thématique : une référence du thème (objet,
 *  modèle, séquence, processus, décision, document) ou un de ses documents locaux. */
export type DocumentationThemeEntry = {
  /** Le thème : son slug et son label. */
  slug: string
  label: string
} & ({ kind: 'element'; element: ThemeElement } | { kind: 'local'; document: ThemeLocalDocument })

export interface DocumentationDocumentDetail extends DocumentationDocument {
  /** Le Markdown (vide pour un lien externe). */
  text: string
  revision?: string
}

export interface DocumentationDirectory {
  id: string
  /** Répertoire parent ; vide à la racine. */
  parent: string
  slug: string
  /** Nom affiché ; vide : le slug en tient lieu. */
  title: string
  state: 'created' | 'modified' | null
  /** Répertoire virtuel, posé par l'écran : « Contrats », ou un contrat (ticket cdebc9cc) ;
   *  « Thèmes », un thème, ou un de ses répertoires par type (ticket 5c0bd047). */
  virtual?: 'contracts' | 'contract' | 'themes' | 'theme' | 'theme_type'
  /** Répertoire virtuel d'un contrat : sa clé. */
  contract?: string
  /** Répertoire d'un thème, ou d'un de ses types : le slug du thème. */
  theme?: string
  /** Sa place parmi ses voisins quand ce n'est pas celle de son nom : les répertoires par
   *  type d'un thème gardent l'ordre de l'écran du thème. */
  order?: number
}

/** Un document d'un contrat, tel que l'arborescence de la Documentation le reçoit. */
export interface DocumentationContractDocument {
  key: string
  subject: string
  /** Rédigé dans le contrat ou fichier joint : `local` ; marqué depuis raw : `raw_copy`. */
  nature: 'local' | 'raw_copy'
  source: string
  path: string
  /** Fichier joint : son nom d'origine ; vide pour un autre document. */
  file?: string
  available: boolean
}

/** Un contrat qui a au moins un document (ticket cdebc9cc). */
export interface DocumentationContract {
  key: string
  name: string
  documents: DocumentationContractDocument[]
}

export interface DocumentationTree {
  directories: DocumentationDirectory[]
  documents: DocumentationDocument[]
  /** Problèmes des fichiers que rien ne rattache à un document. */
  problems: DocumentationProblem[]
  /** Les contrats documentés ; vide sans le droit de lire l'espace Contrats. */
  contracts?: DocumentationContract[]
  /** Les thèmes et leur contenu ; vide sans le droit de lire les thèmes. */
  themes?: DocumentationTheme[]
}

/** Un thème tel que l'arborescence de la Documentation le reçoit (ticket 5c0bd047) : son
 *  contenu a la forme de celui de l'écran du thème (`ThemeDetail`). */
export interface DocumentationTheme {
  slug: string
  label: string
  /** Toutes ses références, par type dans l'ordre des répertoires puis par identité. */
  elements: ThemeElement[]
  documents: ThemeLocalDocument[]
}

// Menu « Thèmes » (epic « Thèmes », ticket eae7f3df) : des répertoires thématiques de
// raccourcis vers la cartographie et la documentation. Un thème vit sous `themes/<slug>/`.
/** Les types d'éléments qu'un thème référence, dans l'ordre de ses répertoires. */
export type ThemeElementType = 'carto_objet' | 'carto_modele' | 'sequence' | 'processus' | 'decision' | 'documentation'

/** Une référence d'un thème : le type de document et l'identité de l'élément. */
export interface ThemeReference {
  /** Un `ThemeElementType` ; autre chose pour une référence mal écrite à la main. */
  type: string
  id: string
}

export interface ThemeProblem {
  path: string
  code: string
  args: Record<string, unknown>
}

// Domaines de la cartographie (epic f2143af8, enabler c3d55735) : une liste propre à la
// cartographie qui range modèles, séquences, processus BPMN et décisions DMN, un seul
// domaine par élément (Gael, 13/12/2026).
/** Ce qui se range dans un domaine : les types des références de thème, mêmes identités. */
export type CartoDomainMemberType = 'carto_modele' | 'sequence' | 'processus' | 'decision'

export interface CartoDomain {
  slug: string
  label: string
  description: string
  path: string
  /** Éléments rangés par genre, tels que le fichier du domaine les cite. */
  counts: Record<CartoDomainMemberType, number>
}

export interface CartoDomainList {
  domains: CartoDomain[]
  problems: ThemeProblem[]
}

export interface ThemeSummary {
  slug: string
  label: string
  description: string
  /** Le manifeste, dans le dépôt de l'espace. */
  path: string
  /** Nombre de références. */
  references: number
  /** Nombre de documents locaux au thème. */
  documents: number
  state: 'created' | 'modified' | null
}

/** Ce qu'un élément porte en plus de son titre, selon son type. */
interface ThemeElementExtra {
  /** Objet de la cartographie : son type, et s'il est une relation. */
  object_type?: string
  object_type_title?: string
  relation?: boolean
  /** Document de la Documentation : sa nature, et l'adresse d'un lien externe. */
  nature?: DocumentationNature
  url?: string
}

/** Une référence d'un thème, avec ce que l'écran en montre. */
export interface ThemeElement extends ThemeReference, ThemeElementExtra {
  /** Vide pour une référence cassée ou qu'on n'a pas le droit de lire. */
  title: string
  /** Faux : référence cassée (élément disparu, référence mal écrite). Nul : la personne
   *  n'a pas le droit de lire l'espace de l'élément. */
  exists: boolean | null
}

/** Un document local au thème : un Markdown rangé dans le répertoire du thème. */
export interface ThemeLocalDocument {
  /** Son slug dans le thème. */
  slug: string
  title: string
  path: string
  state: 'created' | 'modified' | null
}

export interface ThemeLocalDocumentDetail extends ThemeLocalDocument {
  text: string
}

export interface ThemeDetail {
  slug: string
  label: string
  description: string
  path: string
  state: 'created' | 'modified' | null
  /** Les références, par type dans l'ordre des répertoires puis par identité. */
  elements: ThemeElement[]
  documents: ThemeLocalDocument[]
  problems: ThemeProblem[]
  revision?: string | null
}

/** Un élément qu'on peut ajouter à un thème (fenêtre « Ajouter »). */
export interface ThemeCandidate extends ThemeReference, ThemeElementExtra {
  title: string
  in_theme: boolean
}

export interface ThemeCandidateGroup {
  type: ThemeElementType
  /** Combien d'éléments de ce type correspondent ; `elements` peut en rendre moins. */
  total: number
  elements: ThemeCandidate[]
}

export interface ThemeCandidates {
  /** Les types que la personne peut chercher et ajouter. */
  types: ThemeElementType[]
  groups: ThemeCandidateGroup[]
}

/** Un document trouvé par la recherche globale (fenêtre Ctrl+K) : son type, son
 * identité, son nom, ce qui le contient (`context` : le type d'un objet, le référentiel
 * d'une valeur…), la page qui le montre (`url`, sans l'espace : celui qui est regardé) et
 * ce qui a correspondu. `viewable: false` : trouvé, mais sa fiche est refusée. */
export interface GlobalSearchResult {
  section: string
  document_type: string
  identity: Record<string, unknown>
  name: string
  context: string
  path: string
  url: string | null
  match: 'name' | 'identity' | 'content'
  viewable?: boolean
  /** Le propriétaire d'un contrat ou d'une source : sa référence « type/CLÉ » ; son nom et le
   * titre de son type pour qui lit la cartographie. */
  owner?: { ref: string; name?: string; type_title?: string }
}

export interface GlobalSearchSection {
  key: string
  total: number
  results: GlobalSearchResult[]
}

/** Les sections que la personne peut lire, dans l'ordre des puces, et le meilleur résultat. */
export interface GlobalSearchResponse {
  query: string
  total: number
  best: GlobalSearchResult | null
  sections: GlobalSearchSection[]
}

/** Un thème dans la fenêtre « Ajouter dans un thème » d'un élément (ticket c3b4d25d). */
export interface ThemeMembership {
  slug: string
  label: string
  description: string
  /** L'élément est déjà dans ce thème. */
  contains: boolean
}

export interface ThemeMemberships {
  /** Tous les thèmes lisibles, triés par label. */
  themes: ThemeMembership[]
  revision?: string | null
}

// Espace Contrats (epic « Contrats », tickets c6725ef9, 872a2cd7) : une API et ses
// versions, déposées ou marquées depuis raw, et ses documents.
export type ContratFormat = 'openapi' | 'graphql' | 'wsdl' | 'avro' | 'fichiers' | 'messages'

export interface ContratProblem {
  path: string
  code: string
  detail: string
  index?: number
  field?: string
}

/** Un domaine de l'espace Contrats (Gael, 07/12/2026), avec son nombre de contrats. */
/** Un lien d'un domaine de contrats (07/12/2026) : portail développeur, wiki… */
export interface ContratDomainLink {
  label: string
  url: string
}

export interface ContratDomain {
  slug: string
  label: string
  contracts: number
  links?: ContratDomainLink[]
}

export interface ContratSummary {
  key: string
  name: string
  format: ContratFormat
  /** Domaine du contrat (Gael, 07/12/2026) : un slug, porté par le nom de ses fichiers. */
  domain: string
  /** Libellé du domaine (`contrats/<domaine>.yaml`), sinon son slug. */
  domain_label?: string
  path: string
  versions_deposited: number
  versions_raw: number
  /** Contrat de fichiers (ticket c568a195) : les versions écrites dans Ossie. */
  versions_written?: number
  versions_signaled: number
  /** La dernière version ajoutée au manifeste (vignette), null sans version. */
  latest_version?: string | null
  /** Ce qui désigne cette dernière version (nom, vue comprise) : la fiche s'ouvre sur elle. */
  latest_version_ref?: string | null
  documents: number
  problems: ContratProblem[]
  state: 'created' | 'modified' | null
  /** Nombre de relations Flux qui le citent (ticket 38b57b11). */
  flow_count?: number
  /** Tags gouvernés posés (ticket c4377242) ; la fiche en donne le détail. */
  tags?: string[]
  /** Description en Markdown (07/12/2026) ; vide : aucune. */
  description?: string
  /** Propriétaire (ticket 1ec36a9e) : `type/CLÉ` d'un objet de la cartographie ; null : aucun. */
  owner?: string | null
  /** Contrat de messages (ticket 49e90b62) : la technologie de sa dernière version ; null sinon. */
  technology?: ContratMessagesTechnology | null
}

/** Comparer des contrats avant de les associer (ticket e4e7018f) : l'état d'une méthode d'un
 * autre contrat face à la référence (définitions dans `contrats/compare.py`). */
export type ContratCompareState = 'same' | 'close' | 'different' | 'missing'
/** L'état d'un champ dans le détail d'une méthode : `minor` = précision de type ou description. */
export type ContratCompareFieldState = 'same' | 'type' | 'required' | 'missing' | 'extra' | 'minor'

export interface ContratCompared {
  key: string
  name: string
  domain_label: string
  /** La version la plus haute (la dernière du manifeste) ; vide sans version. */
  version: string
  view: string
  view_label: string
  status: 'ok' | 'no_version' | 'unavailable' | 'unreadable'
  error: string
}

export interface ContratCompareField {
  label: string
  type: string
  format: string
  required: boolean
  description: string
}

export interface ContratCompareSection {
  key: string
  /** parameters, request, response, arguments, result, input, output, fault, fields, symbols ;
   * fichiers : shape, columns, values, keys, rules ; messages : envelope, payload */
  kind: string
  name: string
  outcome: boolean
  /** La partie a-t-elle chez la référence (`reference`) et chez chaque autre contrat (sa clé) ? */
  present: Record<string, boolean>
  truncated: boolean
  fields: {
    key: string
    reference: ContratCompareField | null
    others: Record<string, { state: ContratCompareFieldState | null; field: ContratCompareField | null }>
  }[]
}

export interface ContratComparison {
  format: ContratFormat
  /** Faux : format que le serveur ne sait pas encore comparer. */
  supported: boolean
  reference: string
  /** Sous ce taux de ressemblance, les contrats ne semblent pas être le même. */
  threshold: number
  contracts: ContratCompared[]
  rows: { key: string; label: string; cells: Record<string, { state: ContratCompareState; reasons: string[] }> }[]
  extras: Record<string, { key: string; label: string }[]>
  similarity: Record<string, number>
  detail: {
    method: string
    description: Record<string, string>
    sections: ContratCompareSection[]
    /** Contrats OpenAPI reconstruits depuis le code (ticket 9ec29768) : la méthode dans le code,
     * par clé de contrat ; un contrat qui n'est pas reconstruit n'y est pas. */
    code?: Record<string, ContratCodeMethod>
  } | null
  /** Ce qui vaut pour tout un contrat et diffère de la référence (la technologie d'un contrat de
   * messages, ticket bfbd89dd) : signalé en tête de la fenêtre. */
  trait_gaps?: { key: string; trait: string; reference: string; value: string }[]
}

/** Associer des contrats (ticket 551113b9) : le corps du plan et de l'association. */
export interface ContratAssociateBody {
  kept: string
  /** Tous les contrats cochés, le gardé compris. */
  keys: string[]
  /** La vue choisie pour une version d'un absorbé (sa référence) ; vide : aucune. */
  views: { contract: string; version: string; view: string }[]
  confirmed?: boolean
}

export type ContratAssociateAction = 'added' | 'same' | 'replaces'

export interface ContratAssociateStep {
  kind: 'version' | 'document' | 'schema'
  contract: string
  item: string
  target: string
  action: ContratAssociateAction
  origin: string
  view: string
  /** Le contrat dont l'élément déjà en place sous `target` est comparé. */
  against: string
}

export interface ContratAssociateHead {
  key: string
  name: string
  domain_label: string
  owner: string | null
  tags: string[]
}

export interface ContratAssociationPlan {
  kept: ContratAssociateHead
  absorbed: ContratAssociateHead[]
  format: ContratFormat
  views: { key: string; label: string; format: string }[]
  steps: ContratAssociateStep[]
  replaced: number
  objects: { ref: string; name: string; contracts: string[]; cites_kept: boolean }[]
  replaces: string[]
  tags: string[]
  owners_differ: boolean
  public_links: string[]
  naming: { source: string; source_label: string; path: string; key: string }[]
}

/** Un contrat dont un objet de la cartographie est le propriétaire (15/12/2026). */
export interface ContratOwned {
  key: string
  name: string
  format: ContratFormat
  domain: string
  domain_label: string
}

/** Tag gouverné posé sur un contrat ; `known` faux s'il a quitté le vocabulaire. */
export interface ContratTag {
  tag: string
  known: boolean
}

/** Tag posé par règle sur le fichier raw de versions « depuis raw » (en lecture). */
export interface ContratInheritedTag {
  tag: string
  versions: string[]
}

/** Une relation Flux qui cite un contrat (ticket 38b57b11). */
export interface ContratFlowUse {
  ref: string
  name: string
  path: string
  /** Vide : le contrat entier. */
  operation: string
  /** flow_contract_unknown | flow_operation_unknown | flow_file_unknown | flow_schema_*, vide
   *  si la référence tient. */
  broken: string
  /** Schéma complémentaire cité et sa version (ticket 3d6e0c06), vides sinon. */
  schema?: string
  version?: string
  /** Fichier cité d'un contrat de fichiers (sa clé, ticket 9d0054a7), vide sinon. */
  fichier?: string
}

export interface ContratVersionItem {
  /** La référence de la version (ticket 9cfc2116) : son nom, suivi de « @<vue> » quand elle
   * a une vue. C'est elle qui désigne la version dans les adresses de l'API. */
  name: string
  /** Le nom de la version seul, et sa vue (clé, libellé ; vides sans vue). Absents d'une
   * réponse d'avant les vues. */
  version?: string
  view?: string
  view_label?: string
  /** written : version d'un contrat de fichiers, écrite dans Ossie (ticket dd1813f8). */
  origin: 'deposited' | 'raw' | 'written'
  file: string
  source: string
  path: string
  /** Version par URL (ticket 88b24cc4) : l'URL gardée par une version déposée, vide sinon. */
  url?: string
  /** Date de la dernière récupération par URL (ISO 8601, UTC). */
  fetched_at?: string
  /** Swagger 2.0 converti en OpenAPI 3 (ticket 88b24cc4) : le fichier reçu, gardé à côté ; vide sinon. */
  original?: string
  /** Contrat de fichiers (ticket dd1813f8) : note de version et date de mise à jour (ISO 8601, UTC). */
  note?: string
  updated_at?: string
  available: boolean
  /** Reconstruite depuis le code (ticket 17e78b64) : la fiche propose de générer la
   *  description par le compagnon. Absent d'une réponse plus ancienne. */
  from_code?: boolean
  problems: ContratProblem[]
}

/** Lecture d'une URL (ticket 88b24cc4) : l'analyse du contrat trouvé, ou le choix d'une page Swagger UI. */
export type ContratUrlAnalysis =
  | { choices: { url: string; name: string }[] }
  | (ContratVersionAnalysis & { url: string; choices?: undefined })

/** État d'une copie lue par URL par rapport au serveur (ticket 88b24cc4). */
export interface ContratUrlState {
  state: 'current' | 'changed' | 'unreadable'
  code: string | null
}

/** Une version d'un schéma complémentaire (ticket 937bfcea). */
export interface ContratSchemaVersion {
  name: string
  file: string
  url: string
  fetched_at: string
  available: boolean
}

/** Un schéma complémentaire rattaché à une opération du contrat (ticket 937bfcea). */
export interface ContratSchema {
  key: string
  name: string
  operation: string
  format: string
  recognition: string
  versions: ContratSchemaVersion[]
  next_version: string
  problems: ContratProblem[]
  /** Les relations Flux qui citent ce schéma (ticket 3d6e0c06). */
  flows: ContratFlowUse[]
}

export interface ContratSchemaVersionContent {
  schema: string
  name: string
  format: string
  file: string
  text: string
  /** Le JSON Schema lu (JSON ou YAML), pour la lecture facile ; null pour les autres formats. */
  document: unknown
}

/** L'origine d'un document du contrat : rédigé, marqué depuis raw, ou fichier joint
 * (téléversé, gardé tel quel — Gael, 24/12/2026). */
export type ContratDocumentOrigin = 'written' | 'raw' | 'file'

export interface ContratDocumentItem {
  key: string
  subject: string
  version: string
  origin: ContratDocumentOrigin
  source: string
  path: string
  /** Fichier joint : son nom d'origine ; vide pour un autre document. */
  file?: string
  available: boolean
  problems: ContratProblem[]
}

/** Une vue des contrats (ticket 9cfc2116) : déclarée dans les Réglages pour un format. */
export interface ContractView {
  key: string
  label: string
  format: ContratFormat
}

/** Une vue dans la section des Réglages, avec les versions qui la portent. */
export interface ContractViewEntry extends ContractView {
  uses: { contract_key: string; contract_name: string; version: string }[]
}

export interface ContratDetail extends Omit<ContratSummary, 'tags'> {
  /** Les vues du format du contrat, proposées par l'édition d'une version (ticket 9cfc2116). */
  views?: ContractView[]
  tags: ContratTag[]
  tag_vocabulary: string[]
  versions: ContratVersionItem[]
  document_list: ContratDocumentItem[]
  /** Les opérations du contrat, toutes versions confondues (ticket 38b57b11). */
  operations: string[]
  /** Les fichiers d'un contrat de fichiers, toutes versions confondues (ticket 9d0054a7) :
   *  ce qu'une relation Flux cite à la place d'une opération. Vide pour un contrat d'API. */
  files?: { key: string; name: string }[]
  flows: ContratFlowUse[]
  /** Schémas complémentaires (ticket 937bfcea) et les formats qu'on peut déclarer. */
  schemas?: ContratSchema[]
  schema_formats?: string[]
  /** Le nom proposé pour la prochaine version (la suite de la dernière), modifiable. */
  next_version?: string
  /** Le format a son rendu (PDF et page publique) : le contrat se diffuse par un lien
   *  public (ticket a5207031). Aujourd'hui, les contrats de fichiers. */
  shareable?: boolean
  revision?: string | null
}

/** La diffusion d'un contrat (ticket a5207031) : publié ou non, lien public actif (par qui,
 *  quand) ; l'adresse (`path`, sans l'origine) seulement pour qui a le droit de diffuser. */
export interface ContratDiffusion {
  published: boolean
  can_share: boolean
  link: { created_at: string; created_by: string; path: string | null } | null
}

// Contrat de fichiers (epic « Contrats de fichiers », tickets dd1813f8 et c568a195) : le
// contenu d'une version, tel que le format le décrit (`contrats/files_model.py`).
export interface ContratFilesParty {
  key: string
  name: string
}

export interface ContratFilesListValue {
  value: string
  description: string
}

export interface ContratFilesValueList {
  key: string
  name: string
  description: string
  values: ContratFilesListValue[]
}

/** Une clé du catalogue d'une colonne de paires clé-valeur. */
export interface ContratFilesCatalogKey {
  key: string
  type: string
  format: string
  list_key: string
  description: string
}

/** Une colonne qui contient une liste : valeurs simples, ou paires clé-valeur (`pair`). */
export interface ContratFilesMultiple {
  separator: string
  pair: string
  keys: ContratFilesCatalogKey[]
}

export interface ContratFilesColumn {
  name: string
  type: string
  length: number | null
  format: string
  example: string
  description: string
  obligation: string
  list_key: string
  multiple: ContratFilesMultiple | null
}

export interface ContratFilesShape {
  kind: string
  separator: string
  encoding: string
  bom: boolean
  header: boolean
  quote: string
  escape: string
}

export interface ContratFilesCell {
  column: string
  obligation: string
  values: string[]
  keys: string[]
  note: string
}

export interface ContratFilesRule {
  value: string
  emitter: string
  description: string
  cells: ContratFilesCell[]
}

export interface ContratFilesFile {
  key: string
  name: string
  description: string
  emitters: string[]
  name_pattern: string
  shape: ContratFilesShape
  columns: ContratFilesColumn[]
  controlled_by: string
  rules: ContratFilesRule[]
}

export interface ContratFilesSpec {
  parties: ContratFilesParty[]
  files: ContratFilesFile[]
  lists: ContratFilesValueList[]
}

/** Un problème du contenu ; `where` désigne l'élément (« fichiers[1].colonnes[2] »). */
export interface ContratFilesProblem {
  code: string
  detail: string
  where: string
}

/** Une métadonnée d'une colonne (ticket f48544d8). Pour une référence : le genre de la
 * cible (`referentiel`, `definition`, `objet`, `dataset`, `modele`) et sa désignation. */
export interface ContratColumnMetadata {
  type: string
  target: string
  ref: string
}

/** Les métadonnées d'une colonne de la version, rangées dans leur fichier dédié. */
export interface ContratColumnMetadataEntry {
  file: string
  column: string
  items: ContratColumnMetadata[]
}

/** Une cible qu'une référence peut viser ; `type` : le type de la cartographie d'un objet. */
export interface ContratReferenceChoice {
  kind: string
  ref: string
  label: string
  key: string
  type?: string
}

/** Une colonne de contrat qui référence une cible (ticket 682eb892) : la page de la cible la
 * liste. `target` : la désignation visée (utile pour les datasets d'un domaine, demandés d'un coup). */
export interface ContratReferencingColumn {
  contract: string
  contract_name: string
  version: string
  file: string
  column: string
  target: string
}

/** Ce qu'une référence peut viser, limité à ce que la personne peut lire. */
export interface ContratReferenceChoices {
  kinds: string[]
  types: { slug: string; title: string }[]
  choices: ContratReferenceChoice[]
}

export interface ContratSpecification {
  version: string
  /** Une ancienne version : figée, elle ne s'écrit plus. */
  frozen: boolean
  note: string
  updated_at: string
  spec: ContratFilesSpec
  problems: ContratFilesProblem[]
  /** Les métadonnées des colonnes de la version ; absentes : serveur d'avant. */
  metadata?: ContratColumnMetadataEntry[]
  /** Le fichier des métadonnées ne se lit pas (retouché à la main) : le contrat s'ouvre quand même. */
  metadata_problem?: { code: string; detail: string } | null
  column_types: string[]
  obligations: string[]
  shapes: string[]
}

// --- Contrat de messages (MOM, ticket 49e90b62) : le YAML d'une version, clés comprises ---

export type ContratMessagesTechnology = 'kafka' | 'rabbitmq' | 'mqtt' | 'other'

export interface ContratMessagesHeader {
  name: string
  description?: string
  required: boolean
}

/** Les champs d'enveloppe : seuls ceux de la technologie sont écrits. */
export interface ContratMessagesEnvelope {
  topic?: string
  key?: string
  exchange?: string
  exchange_type?: string
  routing_key?: string
  queue?: string
  qos?: number
  retain?: boolean
  headers?: ContratMessagesHeader[]
}

export interface ContratMessagesPayload {
  format: string
  /** Le texte du schéma, tel que saisi (YAML ou JSON) ; absent : pas encore de schéma. */
  schema?: string
  /** Le schéma lu, pour la lecture facile (rendu par le serveur) ; null s'il ne se lit pas. */
  document?: unknown
}

export interface ContratMessagesMessage {
  name: string
  description?: string
  payload: ContratMessagesPayload
}

export interface ContratMessagesChannel {
  name: string
  description?: string
  envelope: ContratMessagesEnvelope
  messages: ContratMessagesMessage[]
}

export interface ContratMessagesSpec {
  technology: string
  channels: ContratMessagesChannel[]
}

export interface ContratMessagesContent {
  version: string
  /** Une ancienne version : figée, elle ne s'écrit plus. */
  frozen: boolean
  note: string
  updated_at: string
  spec: ContratMessagesSpec
  problems: ContratFilesProblem[]
  technologies: ContratMessagesTechnology[]
  /** Les champs d'enveloppe de chaque technologie. */
  envelope_fields: Record<string, string[]>
  exchange_types: string[]
  qos_levels: number[]
  payload_formats: string[]
}

/** Ce que rend une écriture d'un contrat de messages : la fiche relue et le contenu écrit. */
export interface ContratMessagesWrite extends ContratDetail {
  messages: ContratMessagesContent
}

export interface ContratMessagesChannelBody {
  name: string
  description: string
  envelope: ContratMessagesEnvelope
}

export interface ContratMessagesMessageBody {
  name: string
  description: string
  payload: { format: string; schema: string }
}

/** Ce que rend une écriture : la fiche relue et le contenu écrit. */
export interface ContratSpecificationWrite extends ContratDetail {
  specification: ContratSpecification
}

export type ContratFilesFileBody = Pick<ContratFilesFile, 'name' | 'description' | 'emitters' | 'name_pattern' | 'shape'> & {
  create: boolean
}

export type ContratFilesListBody = Pick<ContratFilesValueList, 'name' | 'description' | 'values'> & {
  create: boolean
  /** Les valeurs renommées (ticket a7bf1580) : leurs règles suivent le nouveau nom. */
  renames?: { old: string; new: string }[]
}

export interface ContratVersionAnalysis {
  valid: boolean
  error: { code: string; detail: string } | null
  format: ContratFormat
  detected_format: ContratFormat | null
  suggested_name: string
  /** D'où vient le nom proposé (ticket ac698745) : lu dans le fichier, ou version suivante. */
  suggested_from?: 'file' | 'next'
  replaces: boolean
  taken_by_raw: boolean
  title?: string
  declared_version?: string
  openapi?: string
  operations?: number
  schemas?: number
  /** « swagger-2.0 » : le fichier reçu sera converti en OpenAPI 3 (ticket 88b24cc4) ; null sinon. */
  converted_from?: string | null
  converted_to_yaml?: boolean
}

export interface ContratVersionContent {
  name: string
  format: ContratFormat
  file: string
  text: string
  /** Lecture facile d'une version OpenAPI (celle de l'explorateur raw). */
  readable: RawContractDetail['readable']
  /** Lecture facile des autres formats d'API (GraphQL, ticket 9a218c2b ; WSDL, ticket
   * 48c488ed ; Avro, ticket c25b606e) : la même vue que la page publique et le PDF
   * (`backend/src/ossie_studio/contrats/pdf/graphql.py`, `wsdl.py`, `avro.py`). */
  view: ContratReadableView | null
  /** Le fichier ne se lit pas : pourquoi (la fiche le dit à la place de la lecture facile). */
  readable_error: string | null
  /** Version reconstruite depuis le code (ticket 9ec29768) : d'où vient chaque opération ; null
   * pour un autre contrat. */
  code?: ContratCodeOrigin | null
}

/** Un point d'entrée dans le code. `forge_url` est calculé par le serveur ; null : pas de forge
 * connue, le fichier et la ligne s'affichent en texte. */
export interface ContratCodePlace {
  function: string
  file: string
  line: number | null
  forge_url: string | null
}

export interface ContratCodeOperation extends ContratCodePlace {
  roles: string[]
  policies: string[]
  route_attribute: string
}

/** La méthode d'un contrat reconstruit dans la comparaison, avec de quoi ouvrir sa classe. */
export interface ContratCodeMethod extends ContratCodeOperation {
  /** La source dans l'espace ; vide : source inconnue ici, pas de lien vers l'explorateur raw. */
  source: string
  class_file: string
}

export interface ContratCodeOrigin {
  source: string
  /** Le fichier de schéma raw de la classe (vide pour des fonctions libres). */
  class_file: string
  /** Le fichier des fonctions libres (vide pour une classe). */
  file: string
  module_file: string
  /** Le fichier ouvert par « Ouvrir dans la forge » en tête de la version. */
  main_file: string
  main_forge_url: string | null
  /** Par « VERBE chemin », comme les opérations de la lecture facile. */
  operations: Record<string, ContratCodeOperation>
  unplaced: (ContratCodePlace & { verb: string; reason: string })[]
  collisions: { verb: string; path: string; kept: ContratCodePlace; dropped: ContratCodePlace[] }[]
}

/** Un type écrit dans la notation de son format : `before` + nom + `after` (`[`, `Element`,
 * `!]!` en GraphQL). Commun aux lectures faciles GraphQL, WSDL et Avro. */
export interface ReadableTypeText {
  before: string
  name: string
  after: string
  /** Ancre de sa description dans la vue ; vide : pas de lien (type de base, non décrit). */
  anchor: string
  undescribed: boolean
}

export interface GraphqlArgument {
  name: string
  type: ReadableTypeText
  required: boolean
  /** HTML produit par le serveur à partir du Markdown : sans HTML brut ni image. */
  description: string
}

export interface GraphqlField extends GraphqlArgument {
  arguments: GraphqlArgument[]
}

export interface GraphqlOperation extends GraphqlField {
  /** « Query.elements » : le nom des opérations du contrat et des schémas complémentaires. */
  label: string
}

export type GraphqlRoot = 'query' | 'mutation' | 'subscription'
export type GraphqlKind = 'object' | 'interface' | 'input' | 'enum' | 'union' | 'scalar'

export interface GraphqlView {
  kind: 'graphql'
  roots: { root: GraphqlRoot; type_name: string; anchor: string; description: string; operations: GraphqlOperation[] }[]
  types: {
    name: string
    kind: GraphqlKind
    anchor: string
    description: string
    fields: GraphqlField[]
    values: string[]
    members: ReadableTypeText[]
    interfaces: ReadableTypeText[]
  }[]
}

export type WsdlFacetName =
  | 'length'
  | 'minLength'
  | 'maxLength'
  | 'pattern'
  | 'minInclusive'
  | 'maxInclusive'
  | 'minExclusive'
  | 'maxExclusive'
  | 'totalDigits'
  | 'fractionDigits'

export interface WsdlFacet {
  /** Libellé : `wsdlReadable.facet.*`. */
  facet: WsdlFacetName
  value: string
}

export interface WsdlRestriction {
  values: string[]
  facets: WsdlFacet[]
  /** Une liste de valeurs (`xs:list`). */
  item: ReadableTypeText | null
  /** L'une des valeurs (`xs:union`). */
  members: ReadableTypeText[]
}

export interface WsdlField {
  /** « * » : n'importe quel élément (`xs:any`). */
  name: string
  /** Nom vide : structure anonyme, décrite par `fields`. */
  type: ReadableTypeText
  required: boolean
  repeated: boolean
  /** Un seul des champs du choix. */
  choice: boolean
  attribute: boolean
  /** Texte de la documentation XSD (jamais du HTML). */
  description: string
  restriction: WsdlRestriction | null
  fields: WsdlField[]
  /** Un groupe cité mais absent du fichier (ticket dd80c797) : la ligne « champs du
   * groupe », son nom (`name`, `type`) marqué « non décrit ». Absent sinon. */
  group?: boolean
}

export type WsdlDerivation = 'extension' | 'restriction' | 'type' | ''

export interface WsdlStructure {
  base: ReadableTypeText | null
  derivation: WsdlDerivation
  /** La valeur d'un type complexe à contenu simple. */
  content: ReadableTypeText | null
  fields: WsdlField[]
  restriction: WsdlRestriction | null
}

export type WsdlKind = 'complex' | 'simple' | 'element'

export interface WsdlType extends WsdlStructure {
  name: string
  kind: WsdlKind
  anchor: string
  description: string
}

export interface WsdlMessage {
  name: string
  message: string
  /** Message cité mais absent du fichier. */
  undescribed: boolean
  parts: { name: string; type: ReadableTypeText; structure: WsdlStructure | null }[]
  /** WSDL 2.0 (ticket 9ea15661) : contenu spécial (`#any`, `#none`, `#other`), sans parties. */
  content?: WsdlContent
}

export type WsdlContent = 'any' | 'none' | 'other'

/** Motifs d'échange WSDL 2.0 de la norme (`wsdlReadable.pattern.*`). */
export const WSDL_PATTERNS = ['in-out', 'in-opt-out', 'in-only', 'robust-in-only', 'out-in', 'out-opt-in', 'out-only', 'robust-out-only'] as const

export interface WsdlOperation {
  name: string
  /** Le nom des opérations du contrat et des schémas complémentaires. */
  label: string
  description: string
  /** Action SOAP. */
  action: string
  input: WsdlMessage | null
  output: WsdlMessage | null
  faults: WsdlMessage[]
  /** WSDL 2.0 : le motif d'échange (un de `WSDL_PATTERNS`, ou l'URI d'un autre motif). */
  pattern?: string
  /** WSDL 2.0 : opération reçue d'une interface étendue, qui la déclare. */
  inherited?: string
}

export interface WsdlView {
  kind: 'wsdl'
  name: string
  description: string
  services: { name: string; description: string; ports: { name: string; address: string; protocol: string; style: string }[] }[]
  interfaces: { name: string; description: string; operations: WsdlOperation[] }[]
  types: WsdlType[]
  /** Fichiers cités sans être lus. */
  imports: string[]
  /** « 2.0 » pour un WSDL 2.0 (ticket 9ea15661) ; absent pour un WSDL 1.1. */
  version?: string
}

// Lecture facile Avro (ticket c25b606e) : `backend/src/ossie_studio/contrats/pdf/avro.py`.
export interface AvroLogical {
  name: string
  precision: number | null
  scale: number | null
}

export interface AvroType {
  parts: ReadableTypeText[]
  logical: AvroLogical[]
}

export interface AvroField {
  name: string
  type: AvroType
  required: boolean
  default: string | null
  description: string
  aliases: string[]
}

export interface AvroMessage {
  name: string
  label: string
  description: string
  request: AvroField[]
  response: AvroType | null
  errors: AvroType[]
  one_way: boolean
}

export type AvroKind = 'record' | 'error' | 'enum' | 'fixed'

export interface AvroTypeView {
  name: string
  fullname: string
  kind: AvroKind
  anchor: string
  description: string
  aliases: string[]
  fields: AvroField[]
  symbols: string[]
  default: string | null
  size: number | null
  logical: AvroLogical[]
}

export interface AvroView {
  kind: 'avro'
  form: 'protocol' | 'schema'
  name: string
  namespace: string
  description: string
  messages: AvroMessage[]
  types: AvroTypeView[]
}

/** Lecture facile servie par le serveur, selon le format. */
export type ContratReadableView = GraphqlView | WsdlView | AvroView

/** Un contrat d'une source, pour la page « Exploration des contrats » (ticket 5f34499f). */
export interface CollectedContract {
  source: string
  source_label: string
  /** Le chemin qui ouvre le contrat dans l'explorateur raw (`open=`). */
  path: string
  /** Le chemin montré, et celui sous lequel l'espace Contrats l'expose. */
  exposure_path: string
  /** Le fichier d'origine (celui de la classe, pour un contrat reconstruit). */
  origin_file: string
  name: string
  origin: 'found' | 'code'
  format: ContratFormat
  module_title: string
  /** null : sans « Contrats : lire », l'exposition n'est pas montrée. */
  exposures: ContratExposure[] | null
}

/** Un contrat ou un document de raw exposé dans un contrat (ticket 072448de). */
/** Proposition de la règle de nommage pour exposer un contrat collecté (ticket 1ffc4aab). */
export interface ExposureNaming {
  name: string
  key: string
  by_rule: boolean
  existing: { key: string; name: string; domain: string } | null
  /** Propriétaire de la source s'il désigne encore un objet associable (ticket 83d5fc46) ;
   * vide sinon. Prérempli pour un nouveau contrat, posé sur un contrat existant sans propriétaire. */
  source_owner?: string
  /** Domaine des contrats de la source (slug), présélectionné pour un nouveau contrat ; vide : aucun. */
  source_domain?: string
}

/** Un contrat exposé depuis une source dont le propriétaire change (ticket a7e882d1). */
export interface SourceOwnedContract {
  key: string
  name: string
  /** Propriétaire actuel (`type/CLÉ`) ; null : aucun. */
  owner: string | null
  /** Coché d'office : l'ancien propriétaire de la source, ou aucun. */
  checked: boolean
}

/** Résultat d'un contrat : écrit (`updated`), ou refusé (`error`, code de l'API, et `detail`). */
export interface SourceOwnedContractResult {
  key: string
  updated?: boolean
  owner?: string | null
  error?: string
  detail?: string
}

export interface ContratExposure {
  source: string
  path: string
  kind: 'version' | 'document'
  contract_key: string
  contract_name: string
  format: ContratFormat
  item: string
}

export interface ContratDocumentContent {
  key: string
  subject: string
  version: string
  origin: ContratDocumentOrigin
  source: string
  path: string
  /** Fichier joint : son nom d'origine et sa taille en octets (pas de texte). */
  file?: string
  size?: number | null
  editable: boolean
  available: boolean
  text: string | null
}

// Contrats d'import, page « Connecteurs Imports » du menu Réglages (ticket 7b164d3f,
// epic « Imports par API ») : les contrats des API dont l'application lit des données
// pour ses imports, rangés hors de l'espace Contrats.
export type ImportContractFormat = 'openapi' | 'graphql'

/** Un import qui utilise un contrat (référence `contract` de sa déclaration). */
export interface ImportContractUse {
  target: 'referentiel' | 'cartographie'
  /** Le nom du référentiel, ou le slug du type de la cartographie. */
  owner: string
  slug: string
  label: string
}

export interface ImportContractItem {
  key: string
  name: string
  format: ImportContractFormat
  path: string
  versions: { name: string; file: string; available: boolean }[]
  uses: ImportContractUse[]
  use_count: number
  problems: ContratProblem[]
  state: 'created' | 'modified' | null
  revision?: string | null
}

export interface ImportContractAnalysis {
  valid: boolean
  error: { code: string; detail: string } | null
  /** Format reconnu dans le fichier (null : ni OpenAPI ni GraphQL). */
  format: ImportContractFormat | null
  /** openapi | swagger | graphql */
  spec?: string
  /** Format du contrat complété ou remplacé (null : nouveau contrat). */
  contract_format: ImportContractFormat | null
  suggested_name: string
  replaces: boolean
  openapi?: string
  title?: string
  declared_version?: string
  operations?: number
}

export interface CartoDecisionSummary {
  key: string
  name: string
  path: string
  errors: number
  readable: boolean
  /** DMN 1.2 à 1.6 ; null pour un fichier illisible. */
  version: string | null
  /** L'objet détaillé ; null : non rattachée. */
  detail_of: { key: string; ref: CartoRef; name: string | null; exists: boolean } | null
  decisions: number
  inputs: number
  sources: number
  knowledge_models: number
  tables: number
  /** Données d'entrée qui ne désignent aucun objet de la cartographie. */
  unattached_inputs: number
  preview: CartoDecisionPreview
  dates: CartoDates | null
  state: 'created' | 'modified' | null
  /** Le domaine de la cartographie où il est rangé (slug ; null : sans domaine), enabler c3d55735. */
  domain?: string | null
}

export interface CartoDecisionCheck {
  valid: boolean
  error: { code: string; detail?: string } | null
  version?: string
  has_diagram?: boolean
  decisions?: number
  inputs?: number
  sources?: number
  knowledge_models?: number
  tables?: number
  unattached_inputs?: number
  attached?: number
  name?: string
  suggested_key?: string
  preview?: CartoDecisionPreview
}

export interface CartoDecisionBody {
  key: string
  name: string
  detail_of: string | null
  /** Le domaine où ranger l'élément, dans la même écriture que sa création (facultatif). */
  domain?: string | null
}

// --- Séquences de la cartographie (epic « Cartographie — diagrammes de séquence ») ---

/** Une séquence dans la liste : un fichier Mermaid (`.mmd`) et son annexe (`.extend.yaml`). */
export interface CartoSequenceSummary {
  key: string
  path: string
  annex_path: string
  errors: number
  name: string
  readable: boolean
  /** L'objet détaillé ; null : non rattachée. */
  detail_of: { key: string; ref: CartoRef; name: string | null; exists: boolean } | null
  /** D'où vient une séquence importée depuis raw (ticket 4ddec033) : la source et le
   *  chemin de la copie sous `raw/diagrams/` ; à titre d'information (une copie). */
  origin?: CartoSequenceOrigin | null
  /** Participants qui représentent un objet de la cartographie. */
  participants_linked: number
  /** Messages qui portent une relation Flux de la cartographie. */
  messages_linked: number
  /** Objets liés au diagramme entier (`diagram.references`, ticket d5c307a2). */
  references_count?: number
  /** Participants et messages du diagramme (0 pour une séquence illisible). */
  participants_count: number
  messages_count: number
  /** L'aperçu de la vignette, tronqué par le serveur ; null : séquence illisible. */
  preview: CartoSequencePreview | null
  dates: CartoDates | null
  state: 'created' | 'modified' | null
  /** Le domaine de la cartographie où il est rangé (slug ; null : sans domaine), enabler c3d55735. */
  domain?: string | null
}

/** Un diagramme de séquence collecté dans raw : sa source et le chemin de sa copie. */
export interface CartoSequenceOrigin {
  source: string
  path: string
}

/** L'aperçu d'une séquence dans la liste : les premiers participants et messages du
 *  modèle (lu par le parseur du paquet urban-sequence) ; `more` : il y en a d'autres. */
export interface CartoSequencePreview {
  /** `icon` : l'icône du participant (`items.<alias>.icon`), présente au catalogue (epic 35d47731). */
  participants: { id: string; label: string; type: 'participant' | 'actor'; icon?: string }[]
  messages: { from: string; to: string; arrow: string | null }[]
  more: boolean
  /** Le SVG des icônes citées par l'aperçu, par nom. */
  icons?: Record<string, string>
  /** L'écart effectif entre participants (séquence, sinon espace, sinon 42 ; feature 150a1bcb). */
  participant_gap?: number
}

/** Une séquence ouverte : sa ligne de liste, les problèmes trouvés à la lecture et les
 *  deux fichiers tels qu'ils sont rangés (annexe : null si absente). */
export interface CartoSequenceDetail extends CartoSequenceSummary {
  problems: CartoProblem[]
  content: string
  annex: string | null
  /** La description de la séquence (clé `description` de l'annexe, ticket 000d3a27) ; vide : aucune. */
  description: string
}

/** Les vérifications d'un fichier Mermaid avant import (rien n'est écrit). */
export interface CartoSequenceCheck {
  valid: boolean
  /** `sequence_not_mermaid` ou `sequence_too_large` (avec `limit`). */
  error: ({ code: string } & Record<string, unknown>) | null
  name?: string
  suggested_key?: string
}

export interface CartoSequenceBody {
  key: string
  name: string
  detail_of: string | null
  /** Le domaine où ranger l'élément, dans la même écriture que sa création (facultatif). */
  domain?: string | null
}

/** Un objet ou une relation cité par une séquence, nom à jour (pour l'éditeur). */
export interface CartoSequenceReference {
  ref: CartoRef
  cle: string
  nom: string
  type: string
}

/** Un objet lié au diagramme entier tel qu'écrit dans l'annexe (`cle`, `type`), avec
 *  l'objet trouvé (`ref`, null : introuvable) et son nom à jour (ticket d5c307a2). */
export interface CartoSequenceDiagramReference {
  cle: string
  type: string
  nom: string
  ref: CartoRef | null
}

/** Le lien d'un participant ou d'un message (`items.<id>.reference`, ticket 481c0dc1) tel
 *  qu'écrit (`cle`, `type`), avec l'objet trouvé (`ref`, null : introuvable) et son nom à
 *  jour. */
export interface CartoSequenceItemReference extends CartoSequenceDiagramReference {
  item: string
}

/** Ce que reçoit l'éditeur `urban-sequence` à l'ouverture (`setSource({ mermaid, extend })`).
 *  Une annexe écrite avant le ticket 481c0dc1 arrive avec `reference` à la place des
 *  anciennes clés `objet` et `flux`. */
export interface CartoSequenceContent {
  key: string
  mermaid: string
  extend: Record<string, unknown> | null
  references: CartoSequenceReference[]
  /** Les objets liés au diagramme entier, noms à jour : l'éditeur les applique. */
  diagram_references?: CartoSequenceDiagramReference[]
  /** Les liens des participants et des messages, noms à jour : l'éditeur les applique. */
  item_references?: CartoSequenceItemReference[]
  /** Le catalogue d'icônes résolu de l'espace, nom → SVG : la propriété `icons` du composant
   *  (feature 23c300db). Absent d'un serveur plus ancien. */
  icons?: Record<string, string>
  /** L'écart entre participants (feature 150a1bcb). Absent d'un serveur plus ancien. */
  participant_gap?: SequenceGap
}

/** L'écart entre participants d'une séquence : `value`, l'effectif donné au composant
 *  (`participantGap`) ; `own`, la valeur propre à la séquence (racine de l'annexe, null :
 *  aucune ou invalide) ; `space`, le réglage de l'espace (null : aucun). */
export interface SequenceGap {
  value: number
  source: 'sequence' | 'espace' | 'defaut'
  own: number | null
  space: number | null
  default: number
  max: number
}

/** Le réglage des séquences de l'espace (`cartographie/personnalisation/sequence.yaml`). */
export interface SequenceSettingsAnswer {
  path: string
  /** null : pas de réglage, les séquences prennent `default`. */
  participant_gap: number | null
  default: number
  max: number
  problems: CartoProblem[]
  revision?: string | null
}

/** Un objet de l'espace dans la boîte à outils d'une séquence : un clic en fait un
 *  participant (`items.<alias>.reference` = `{ cle: key, type, nom: name }`). `icon` : SVG
 *  d'un trait en `currentColor`. */
export interface CartoSequenceObjectTool {
  ref: CartoRef
  key: string
  name: string
  type: string
  type_label: string
  archimate: string
  icon: string
  /** L'icône associée au type de l'objet (`x-sequence-icon`), au catalogue : posée quand on
   *  lie un participant sans icône à cet objet (feature 23c300db). */
  sequence_icon?: string | null
}

/** Une relation Flux de l'espace, que peut porter un message (`items.<id>.reference` =
 *  `{ cle: key, type, nom: name }`). */
export interface CartoSequenceFlowTool {
  ref: CartoRef
  key: string
  /** Le type de la relation dans l'espace. */
  type: string
  name: string
  source: string | null
  target: string | null
  source_name: string | null
  target_name: string | null
}

/** La boîte à outils de l'éditeur d'une séquence : tous les objets de l'espace (hors
 *  relations) et toutes les relations Flux, triés par nom. */
export interface CartoSequenceToolbox {
  objets: CartoSequenceObjectTool[]
  flux: CartoSequenceFlowTool[]
}

/** Un objet de la cartographie référencé par une décision, nom à jour (`HostObject`
 * du contrat d'urban-dmn). */
export interface CartoDmnObject {
  cle: string
  nom: string
  type: string
}

/** La relation qui manque entre un objet posé et l'objet détaillé (ticket 370d1409). */
export interface CartoDmnMissing {
  relation: string
  source: CartoRef
  source_name: string
  target: CartoRef
  target_name: string
}

/** Un outil de la boîte à outils d'une décision : ce qu'il faut pour le poser. */
export interface CartoDmnTool {
  cle: string
  nom: string
  type: string
  ref: CartoRef
  /** L'élément DMN créé à la pose (`kind` d'urban-dmn) ; décision et BKM selon la
   *  personnalisation (ticket 78636c31). */
  element: 'inputData' | 'knowledgeSource' | 'decision' | 'bkm'
  icone: string
  description: string
  relation_manquante?: CartoDmnMissing
}

/** Le style d'une forme DMN réglé par type (ticket 78636c31) : couleurs `#rrggbb` et motif
 * de trait. */
export interface DmnShapeStyle {
  fond?: string
  trait?: string
  police?: string
  motif?: 'solid' | 'dashed' | 'dotted'
}

/** La personnalisation des diagrammes DMN (`cartographie/personnalisation/dmn.yaml`) :
 * types ArchiMate admis par élément DMN (élément absent : tous), style par type ArchiMate. */
export interface DmnSettings {
  admis: Partial<Record<'input_data' | 'knowledge_source' | 'decision' | 'business_knowledge_model', string[]>>
  styles: Record<string, DmnShapeStyle>
}

export interface DmnSettingsAnswer {
  path: string
  reglages: DmnSettings
  /** Les types ArchiMate d'objet sur lesquels l'espace a bâti des types (lignes de l'écran). */
  types: { archimate: string; label: string; types: { slug: string; title: string }[] }[]
  /** Types réglés dont plus aucun type de l'espace ne dépend. */
  absents: string[]
  problems: CartoProblem[]
  revision?: string | null
}

/** Une icône du catalogue des séquences (feature 2299a04a) : jeu de base d'Ossie ou SVG de l'espace. */
export interface SequenceIcon {
  name: string
  origin: 'ossie' | 'espace'
  /** Icône de l'espace qui porte le nom d'une icône d'Ossie : elle la remplace. */
  overrides: boolean
  /** Chemin du fichier dans le dépôt ; null pour une icône d'Ossie. */
  path: string | null
  svg: string
  /** Les types de la cartographie qui proposent cette icône (`x-sequence-icon`). */
  types: string[]
  /** État dans le brouillon : `created`, `modified`, ou null. */
  state: 'created' | 'modified' | null
}

export interface SequenceIconsAnswer {
  path: string
  max_bytes: number
  icons: SequenceIcon[]
  /** Fichiers du dossier des icônes que rien ne reconnaît : signalés, jamais supprimés. */
  problems: CartoProblem[]
  /** Après un retrait : l'icône d'Ossie de même nom revient. */
  restored?: boolean
  revision?: string | null
}

export interface CartoDmnToolGroup {
  id: 'lies' | 'autres' | 'objets'
  outils: CartoDmnTool[]
}

// --- Référentiels (epic « Référentiels », ticket 829a86a7) ---------------------------------

export interface ReferentielSummary {
  name: string
  title?: string
  description?: string
  key?: string[]
  /** Tags libres du référentiel (`x-tags`, ticket 43478978). */
  tags?: string[]
  /** À usage interne de l'application (`x-interne`, ticket 46a4c5cb). */
  internal?: boolean
  count?: number
  unpublished: boolean
  error?: string
}

export interface ReferentielDetail {
  name: string
  title: string
  model: Record<string, unknown>
  model_yaml: string
  model_path: string
  count: number
  /** À usage interne de l'application (`x-interne`, ticket 46a4c5cb). */
  internal?: boolean
  unpublished: boolean
  readonly: boolean
  revision?: string | null
  /** Réglages d'affichage par propriété, toutes clés comprises (fichier d'extension du
   *  modèle, ticket 675c2a5a). */
  proprietes?: Record<string, Record<string, unknown>>
  /** Les icônes qu'emploient les affichages par valeur ({code: {label, svg}}, ticket 1341837e). */
  icones?: Record<string, { label: string; svg: string }>
  /** Les champs contraints dont le référentiel visé est absent ou à clé composée (modèle
   *  venu de Git, ticket f3363062) : signalés, pas refusés à la lecture. */
  constraint_problems?: ReferentielProblem[]
}

/** Les valeurs d'un référentiel visé par un champ contraint (ticket f3363062) : la clé,
 *  enregistrée, et son label (`x-label`, null sans label). */
export interface ReferentielChoices {
  title: string
  labelled: boolean
  error: string | null
  items: { key: string | number | boolean; label: string | null }[]
}

export interface SourceImpacts {
  assets: { path: string; enriched: boolean }[]
  contracts: { contract: string; name: string; kind: 'version' | 'document'; item: string }[]
  /** `asset` : l'asset dont vient le dataset (relatif à `assets/`) ; `convertible` : dérivé,
   *  il peut devenir un dataset manuel à la suppression (ticket f131a8a5). */
  datasets: { domain: string; label: string; dataset: string; asset: string; convertible: boolean }[]
}

export interface ReferentielProblem {
  path: string
  code: string
  detail: string
  // Problème d'une valeur : son rang dans la liste vérifiée, et le chemin du champ.
  index?: number
  field?: string
}

export interface ReferentielModelPreview {
  ok: boolean
  model_problems: ReferentielProblem[]
  values: number
  valid: number
  removed: { property: string; values: number }[]
  /** Ticket fdc18553 : les propriétés renommées, à toute profondeur (chemins
   *  « parent › enfant », « [] » pour les éléments d'une liste) ; leurs valeurs
   *  gardent leur donnée sous le nouveau nom. Absent d'un serveur plus ancien. */
  renamed?: { from: string; to: string; values: number }[]
  problems: ReferentielProblem[]
  problem_count: number
  duplicates: string[]
}

/** Format d'un import ; « rest » : la réponse d'une API REST (ticket cca4fc61) ;
 * « graphql » : le contenu de `data` d'une API GraphQL (ticket 28032759). */
export type ImportFormat = 'csv' | 'json' | 'xlsx' | 'rest' | 'graphql'

/** Les formats d'API : un appel fait par le serveur remplace le fichier d'exemple. */
export const IMPORT_API_FORMATS: readonly ImportFormat[] = ['rest', 'graphql']

export function isApiImportFormat(format: ImportFormat | undefined): format is 'rest' | 'graphql' {
  return format !== undefined && IMPORT_API_FORMATS.includes(format)
}

export interface ReferentielImportSummary {
  slug: string
  label: string
  format: ImportFormat
  separator: string
  encoding: string
  header: boolean
  /** Feuille d'un classeur xlsx (ticket 6f6066e9) ; vide : la seule, ou à choisir. */
  sheet: string
  /** Stratégie de suppression des éléments absents du fichier (ticket 6d36073b). */
  deletion: ImportDeletion
  last_import: string | null
  last_import_by?: string | null
  /** Clé du contrat d'import lu (formats d'API, tickets 7b164d3f et cca4fc61). */
  contract?: string
}

export interface ReferentielImportDetail extends ReferentielImportSummary {
  template: string
  example_name: string
  example_size: number
  paths: string[]
  template_problems?: TemplateProblem[]
  /** Format « API REST » (ticket cca4fc61) : l'opération choisie dans le contrat, la
   * requête JSON (forme d'urban-http, avec son chemin) et la connexion d'API de l'espace
   * qu'elle cite (ticket 06e4a2f2 : son slug ; l'adresse de base, l'authentification et le
   * secret sont ceux de la connexion). Format « GraphQL » (ticket 28032759) : le champ
   * racine de `Query` choisi, la requête (chemin, requête GraphQL, variables). */
  operation?: string
  request?: Record<string, unknown> | null
  connection?: string
  /** La connexion citée n'est pas (ou plus) une connexion d'API de l'espace : ni essai ni
   * import ne partent. */
  connection_missing?: boolean
  connection_label?: string | null
  connection_base_url?: string | null
  /** Son mode d'authentification et ses réglages non secrets (nom d'une clé d'API, adresse
   * du jeton OAuth2), pour le curl ; jamais rien de son secret. */
  connection_auth_mode?: ApiAuthMode | null
  connection_auth?: Record<string, unknown> | null
  /** Ancien format (secret, réglages d'authentification, adresse complète dans la
   * déclaration) : ce qu'il porte encore. Refusé tant que l'import n'est pas enregistré
   * avec une connexion. */
  legacy?: string[]
  /** Le réglage de pagination (ticket 1d19915c) ; null ou absent : « Aucune ». */
  pagination?: Record<string, unknown> | null
}

/** Un format d'API tel que l'écran le montre : « API REST » (ticket cca4fc61) ou
 * « GraphQL » (ticket 28032759, même forme ; `request` : adresse, requête, variables). */
export interface ImportRest {
  contract: string
  operation: string
  /** Le slug de la connexion d'API de l'espace (ticket 06e4a2f2). */
  connection: string
  request: Record<string, unknown> | null
  /** Le réglage de pagination affiché (ticket 1d19915c) ; absent : « Aucune ». */
  pagination?: Record<string, unknown>
}

/** « Tester » : la réponse de l'appel fait par le serveur, secret masqué. */
export interface ImportRestTest {
  status: number
  reason: string
  duration_ms: number
  content_type: string
  content: string
  count: number
  /** L'appel : méthode et adresse sans paramètres. */
  target: string
  /** Pagination (ticket 1d19915c) : le mode, et la page suivante trouvée sur la première
   * page (numéro, décalage, curseur ou adresse, secret masqué) ; null : une seule page. */
  pagination?: string
  next?: string | null
}

/** Une opération d'un contrat d'import, avec sa requête préremplie : OpenAPI (méthode et
 * chemin, requête JSON complète) ou GraphQL (champ racine de `Query` et son type ;
 * `request` : `query` et `variables`, l'adresse reste à donner — ticket 28032759). */
export interface ImportContractOperation {
  id: string
  method?: string
  path?: string
  summary: string
  operation_id?: string
  /** GraphQL : le nom du champ racine et son type (`[Pays!]!`). */
  name?: string
  type?: string
  /** OpenAPI : l'adresse complète que décrit le contrat (ticket 06e4a2f2) ; l'écran en
   * tire le chemin sous l'adresse de base de la connexion choisie. */
  url?: string
  request: Record<string, unknown>
}

/** Une erreur d'une requête GraphQL par rapport au contrat (ou de la réponse). */
export interface ImportGraphqlError {
  message: string
  path?: string
  line: number | null
  column: number | null
}

/** La vérification d'une requête GraphQL par rapport au contrat, sans appel. */
export interface ImportGraphqlCheck {
  /** Faux : pas de contrat choisi, seule la syntaxe a été vérifiée. */
  checked: boolean
  errors: ImportGraphqlError[]
}

export interface ImportReading {
  separator: string
  encoding: string
  header: boolean
  sheet?: string
}

export interface ImportPreview {
  columns: string[]
  rows: Record<string, unknown>[]
  count: number
  /** Filtres de l'aperçu (ticket 32e41ab7) : numéro de chaque ligne montrée dans le
   * fichier, et nombre de lignes retenues sur tout le fichier. */
  numbers?: number[]
  matched?: number
  paths: { path: string; kind: string; description: string }[]
  /** Classeur xlsx : ses feuilles ; `sheet_required` tant qu'aucune n'est choisie. */
  sheets?: string[]
  sheet_required?: boolean
  /** Colonnes face aux propriétés du modèle (ticket 221d832b) ; vide sans en-tête. */
  comparison?: { column: string; property: string | null; chosen?: boolean; proposed: string }[]
  /** Les propriétés du modèle, à choisir pour chaque colonne (ticket 47716786). */
  properties?: string[]
  /** Colonnes renommées à la lecture du fichier (ticket a05d54fb). */
  notes?: ImportReadingNote[]
}

export interface TemplateProblem {
  code: string
  message: string
  line: number | null
  column: number | null
}

export type ImportNearHow = 'prefix' | 'suffix' | 'extra_prefix' | 'case' | 'other_type' | 'ambiguous' | 'name'

/** Clés produites / clés existantes, rapprochements et écart commun. */
export interface ImportDiagnosis {
  field: string
  lines: number
  produced: string[]
  existing: { type: string; title: string; count: number; keys: string[] }[]
  near: { value: string; match: string; how: ImportNearHow; part?: string }[]
  common: { how: ImportNearHow; count: number; of: number; part?: string; type?: string } | null
}

/** Un groupe d'erreurs : même cause, même champ ; les valeurs les plus fréquentes. */
export interface ImportErrorGroup {
  code: string
  field: string
  /** Le message type, la valeur propre à la ligne remplacée par « … ». */
  message: string
  lines: number
  count: number
  distinct: number
  values: { value: string; count: number; where: string }[]
}

export interface ImportTrialError {
  value?: string | null
  where: string
  code: string
  message: string
  path: string | null
  expected: string | null
  field: string
  key?: string
  /** Les objets existants en cause d'une erreur de dédoublonnage (ticket 468a71e0). */
  objects?: ImportErrorObject[]
}

/** Un objet existant qu'une ligne désigne (ticket 468a71e0) : sa fiche, et par quoi la
 * ligne l'a retrouvé (sa clé, des identifiants de dédoublonnage). */
export interface ImportErrorObject {
  key: string
  ref: string
  type: string
  type_title: string
  name: string
  by: string[]
  by_key: boolean
}

/** Une utilisation qui retient un élément à supprimer (pour la cartographie : une
 * relation qui vise l'objet, et l'objet à son autre bout). */
export interface ImportUsage {
  ref: string
  key: string
  name: string
  type: string
  type_title: string
  role: 'source' | 'target'
  other: { ref: string | null; key: string | null; name: string | null; type_title: string | null }
}

/** Pourquoi un élément absent du fichier est gardé (ticket 6d36073b). */
export type ImportKeptReason = 'strategy_keep' | 'not_created' | 'in_use' | 'line_in_error'

export interface ImportTrialDifference {
  key: string
  /** `replaced` : une relation de la cartographie dont la source ou la cible change,
   * remplacée sous la même clé (ticket 91d9830f). */
  kind: 'new' | 'modified' | 'replaced' | 'deleted' | 'kept'
  where: string
  value?: Record<string, unknown>
  changes?: { property: string; before: unknown; after: unknown }[]
  /** La fiche de l'élément (`type/CLÉ` d'un objet de cartographie). */
  ref?: string
  reason?: ImportKeptReason
  usages?: ImportUsage[]
}

export interface ImportTrial {
  ok: boolean
  /** Des lignes en erreur, les autres écrites (ticket e55c6b19). */
  partial?: boolean
  template_problems: TemplateProblem[]
  lines?: number
  new?: number
  modified?: number
  /** Relations dont la source ou la cible change, remplacées (ticket 91d9830f) : comptées
   * à part des modifiées pour que la personne les voie avant d'importer. */
  replaced?: number
  unchanged?: number
  deleted?: number
  /** Absents du fichier gardés (toutes raisons), dont gardés car encore utilisés. */
  kept?: number
  kept_in_use?: number
  errors?: number
  error_details?: ImportTrialError[]
  /** Toutes les erreurs regroupées par cause et champ (ticket 6a8b5e78). */
  error_groups?: ImportErrorGroup[]
  /** Diagnostic d'ensemble des extrémités introuvables (ticket 94ad0499). */
  diagnosis?: ImportDiagnosis | null
  /** Lignes taguées par la cible (ticket 43478978), dont refusées par la personne. */
  tagged?: number
  refused?: number
  tagged_lines?: ImportTaggedLine[]
  differences?: ImportTrialDifference[]
  /** Les modèles qui citent un objet que l'import va supprimer (ticket c2639308). */
  models_citing?: ImportModelCiting[]
  /** Colonnes renommées à la lecture du fichier (ticket a05d54fb). */
  reading_notes?: ImportReadingNote[]
  /** Cartographie (ticket 976a3dc3) : lignes forcées par la personne, et toutes les lignes
   * qu'une case « forcer » remplace, forcées ou non. Absents pour un référentiel. */
  forced?: number
  forceable_lines?: ImportForceableLine[]
  /** Cartographie, essai seulement (ticket 3 bis, epic 55308e93) : les actions (`create`,
   * `update`, `delete`) que le profil n'a pas sur le type importé et que l'import réel
   * demanderait. Absent d'un référentiel et d'un ancien serveur. */
  forbidden_actions?: string[]
}

/** Une relation encore utilisée dont le fichier change la source ou la cible (ticket
 * 976a3dc3) : en erreur, ou déjà forcée (`forced`) et alors remplacée. */
export interface ImportForceableLine {
  where: string
  key: string
  field: string
  message: string
  forced: boolean
}

/** Un en-tête en double, la colonne lue sous un autre nom (ticket a05d54fb) ;
 * `position` : son rang dans le fichier, 1 = la première. */
export interface ImportHeaderRenamedNote {
  code: 'header_renamed'
  column: string
  renamed: string
  position: number
}

/** Des lignes ont des cellules non vides au-delà des `columns` colonnes de l'en-tête, non
 * lues (ticket bc637374) : `lines`, les premières (numéros de ligne), `count`, leur nombre. */
export interface ImportExtraCellsNote {
  code: 'extra_cells'
  lines: number[]
  count: number
  columns: number
}

export type ImportReadingNote = ImportHeaderRenamedNote | ImportExtraCellsNote

export interface ImportModelCiting {
  slug: string
  name: string
  /** Les objets supprimés qu'il cite, en `type/CLÉ`. */
  objects: string[]
}

/** Un tag d'une ligne : une valeur absente du référentiel lié. */
export interface ImportTag {
  code: string
  property: string
  properties: string[]
  referentiel: string
  title: string
  value: string
}

export interface ImportTaggedLine {
  where: string
  key: string
  kind: 'new' | 'modified' | 'replaced' | 'unchanged'
  tags: ImportTag[]
  refused: boolean
}

/** La décision de la personne sur les lignes taguées : vues, et celles refusées. */
/** Ce que la page montre sans l'avoir enregistré (ticket c8cdafe4) : chaque champ
 * absent laisse l'import lire la valeur enregistrée. `example` : le fichier d'exemple
 * choisi mais pas encore déposé. */
/** Un objet relié à un autre par une relation de la cartographie (recherche dans un
 * diagramme) : `name` est son nom, ou sa clé s'il n'en a pas. */
export interface CartoRelatedObject {
  ref: CartoRef
  key: string
  name: string
  type_title: string
}

/** Réponse de la suppression en masse d'objets (ticket b37d0fbe). */
export interface CartoBulkDelete {
  deleted: string[]
  kept: {
    ref: string
    reason: 'not_found' | 'in_model' | 'in_use' | 'forbidden' | 'locked' | 'locked_type' | 'locked_object' | 'locked_end'
    by: string[]
  }[]
  revision: string | null
}

export interface ImportShown {
  template?: string
  deletion?: ImportDeletion
  reading?: ImportReading
  example?: File
  /** « API REST » : la requête et le secret affichés (ticket cca4fc61). */
  rest?: ImportRest
  /** Les identifiants de dédoublonnage affichés, non enregistrés (ticket 468a71e0). */
  dedup?: ImportDedupIdentifier[]
  /** Les relations forcées dans le résultat de l'essai (ticket 976a3dc3), par leur clé. */
  force?: string[]
}

/** Un identifiant de dédoublonnage d'un import (ticket 468a71e0) : un nom, et les champs
 * dont les valeurs, toutes égales, désignent le même objet. */
export interface ImportDedupIdentifier {
  name: string
  fields: string[]
}

/** Le réglage du dédoublonnage d'un import, et les champs qu'un identifiant peut retenir. */
export interface ImportDedup {
  identifiers: ImportDedupIdentifier[]
  fields: string[]
}

export interface ImportReview {
  refuse: string[]
}

/** Stratégie de suppression d'un import (ticket 6d36073b) : garder les absents,
 * supprimer ceux que cet import a créés, ou les supprimer tous. */
export type ImportDeletion = 'keep' | 'created' | 'all'
export const IMPORT_DELETIONS: ImportDeletion[] = ['keep', 'created', 'all']

/** Compte rendu d'un import abouti (refusé : erreur `import_refused`, compte rendu
 * dans `error_args.report`). `revision` nulle : aucun changement. `run_id` : son
 * exécution dans le journal (page des éléments gardés car utilisés). */
export interface ImportRunResult extends ImportTrial {
  deletion: ImportDeletion
  file: string
  revision: string | null
  run_id: number
  last_import: string | null
}

/** Une exécution d'import et ses éléments gardés car encore utilisés. */
export interface ImportRun {
  id: number
  owner: string
  slug: string
  label: string
  at: string
  by: string
  file: string
  /** Pages lues d'une API paginée (ticket 1d19915c) ; null : sans pagination. */
  pages?: number | null
  deletion: ImportDeletion
  deletion_label: string
  outcome: string
  counts: { new: number; modified: number; replaced?: number; deleted: number; kept: number; tagged?: number; refused?: number; forced?: number }
  kept_in_use: { key: string; ref: string | null; usages: ImportUsage[] }[]
}

export interface ReferentielCommit {
  sha: string
  author: string
  date: string
  message: string
}

/** Un composant embarqué et sa licence (page « Licences », ticket d66ecb98). */
export interface LicenceComponent {
  name: string
  version: string
  /** Identifiant SPDX (ou expression) ; vide : licence à vérifier. */
  license: string
  url: string
  /** Texte des fichiers de licence du paquet, copyright compris ; vide s'il n'en livre pas. */
  text: string
}

/** Une liste produite au build d'une image. */
export interface LicenceFile {
  generated_at: string
  components: LicenceComponent[]
}

/** L'identité d'un document ou d'un répertoire de la Documentation dans une adresse :
 *  chaque segment encodé, les `/` gardés (la route prend un chemin). */
function documentationIdPath(id: string): string {
  return id.split('/').map(encodeURIComponent).join('/')
}

/** Un secret tel que l'API le rend : jamais sa valeur. Celui d'une personne, ou celui de
 * l'application (sans propriétaire) ; aucun ne se partage (ticket b8e6820c). */
export type SecretRow = {
  slug: string
  label: string
  category: string
  updated_at: string
}

type SecretCatalog = {
  categories: Record<string, string>
  category_inputs: Record<string, string>
}

/** Ce qu'il faut pour créer un secret. */
export type SecretCreateBody = {
  slug: string
  label: string
  category: string
  value?: string
  key_file?: string
  passphrase?: string
  /** Catégories « user_token » (Listmonk) : l'utilisateur d'API ; `value` porte le jeton. */
  username?: string
  verify?: { engine: string; params: Record<string, string> }
}

type SecretCreated = { slug: string; identity?: string; server_version?: string }

const secretValueBody = (value: string, username?: string) =>
  JSON.stringify(username === undefined ? { value } : { value, username })

// Règles de tags, règles de classification, profils de relations : un seul `PUT`
// sert à créer et à modifier (ticket d86cb6ef). `create` dit au serveur que
// l'appelant CRÉE : un identifiant déjà pris est alors refusé (409) au lieu d'être
// remplacé. Sans lui, l'URL est celle d'avant : une modification ne change pas.
interface SaveOptions {
  create?: boolean
}
const createFlag = (options?: SaveOptions) => (options?.create ? '?create=true' : '')

// La branche que montre l'écran, en paramètre d'adresse (ticket 37b89b0f) ; rien sans elle.
const branchParam = (sep: '?' | '&', branchId?: string | null) =>
  branchId ? `${sep}branch_id=${encodeURIComponent(branchId)}` : ''

/** Le chemin d'un contrat dans l'API de l'espace Contrats. */
function contratPath(spaceId: string, branchId: string, key: string): string {
  return `/api/spaces/${spaceId}/branches/${branchId}/contrats/${encodeURIComponent(key)}`
}

/** Le chemin du contenu d'une version d'un contrat de messages (ticket 49e90b62). */
function messagesPath(spaceId: string, branchId: string, key: string, version: string): string {
  return `${contratPath(spaceId, branchId, key)}/messages/versions/${encodeURIComponent(version)}`
}

/** Le chemin du contenu d'une version d'un contrat de fichiers. */
function specPath(spaceId: string, branchId: string, key: string, version: string): string {
  return `${contratPath(spaceId, branchId, key)}/versions/${encodeURIComponent(version)}`
}

// --- Clichés d'un diagramme exposé sur un site tiers (ticket 713ea657) -------------------

/** Genres de diagramme exposables, tels que le serveur les nomme (séquences : ticket f67dbc4b ;
 * processus BPMN : ticket 59ac0d8d ; décisions DMN, graphe seul : ticket acbc47fe ; diagrammes
 * de datasets — domaine, dataset, diagramme ajouté : ticket 91a40b5e). */
export type SnapshotGenre = 'modeles' | 'sequences' | 'processus' | 'decisions' | 'classes'

export interface SnapshotFrameValue {
  cx: number
  cy: number
  zoom: number
  width: number
  height: number
}

/** Un cliché de la liste : `lost` quand le pointeur de Git n'a plus d'entrée d'index. */
export interface SnapshotItem {
  id: string
  state: 'ok' | 'lost'
  /** L'adresse du lien, sans l'origine. */
  path?: string
  format?: 'png' | 'svg'
  view?: string | null
  /** Le nom de la vue dans la version publiée (ticket f77ca91b) ; absent : montrer `view`. */
  view_name?: string | null
  frame?: SnapshotFrameValue
  created_at?: string
  computed_at?: string
  last_loaded_at?: string | null
  /** Le GUID est listé dans le `<document>.extend.yaml` de la vue lue. */
  pointed: boolean
}

/** Le facteur de l'image, les tailles proposées et les bornes du cadre : données par le
 * serveur, seul endroit où elles s'écrivent. */
export interface SnapshotFrameSettings {
  scale: number
  presets: { width: number; height: number }[]
  min: number
  max: number
  zoom_min: number
  zoom_max: number
}

export interface SnapshotList {
  genre: SnapshotGenre
  key: string
  /** Le document a une version publiée : le cliché la montre. */
  published: boolean
  /** L'empreinte de la version publiée, renvoyée à la création. */
  fingerprint: string | null
  /** Le brouillon modifie le document : le cliché n'en montre pas les modifications. */
  draft_changed: boolean
  can_expose: boolean
  frame: SnapshotFrameSettings
  formats: ('png' | 'svg')[]
  items: SnapshotItem[]
}

export interface SnapshotCreate {
  genre: SnapshotGenre
  key: string
  view?: string
  format: 'png' | 'svg'
  frame: SnapshotFrameValue
  fingerprint: string
  image: Blob
}

/** Un recadrage (ticket 9ad67d49) : le format reste celui du lien. */
export interface SnapshotReframe {
  view?: string
  format: 'png' | 'svg'
  frame: SnapshotFrameValue
  fingerprint: string
  image: Blob
}

function snapshotsPath(spaceId: string, branchId: string): string {
  return `/api/spaces/${spaceId}/branches/${branchId}/cliches`
}

/** D'où un cliché tire son dessin : la version publiée (le prendre, ticket 713ea657) ou le
 * contenu qui va être publié (le recalculer à la publication, ticket 417b9411). */
export type SnapshotSource = 'published' | 'merged'

/** Un cliché que la publication du brouillon concerne (ticket 417b9411) : à recalculer
 * (`stale`, la publication est bloquée), recalculé en attente de la fusion (`synced`), ou
 * dont le lien va disparaître avec son document (`removed`). */
export interface SnapshotSyncItem {
  id: string
  state: 'stale' | 'synced' | 'removed'
  genre: SnapshotGenre
  key: string
  document: string
  view: string | null
  format: 'png' | 'svg'
  frame: SnapshotFrameValue
  path: string
  computed_at: string
  /** L'empreinte du contenu qui va être publié ; null pour un document supprimé. */
  fingerprint: string | null
}

export interface SnapshotSyncList {
  items: SnapshotSyncItem[]
  stale: number
  scale: number
}

/** Téléchargement d'une sauvegarde de l'instance (ticket 4bd30611) : envoyé par un
 * formulaire POST, pour que le navigateur écrive l'archive sur le disque au fil de l'eau. */
export const BACKUP_URL = '/api/admin/backup'

/** Restauration d'une sauvegarde (ticket 2f779193). */
export const RESTORE_URL = '/api/admin/restore'

export type RestoreState = 'none' | 'inspecting' | 'ready' | 'refused' | 'running' | 'done' | 'failed'

export interface RestoreSummary {
  created_at: string
  ossie_version: string
  schema_version: number
  instance_schema_version: number
  users: number
  spaces: number
  archive_bytes: number
  your_account_present: boolean
  your_account_admin: boolean
  public_url: string
}

export interface RestoreReview {
  public_url: string
  oidc_connectors: { label: string; issuer: string }[]
  sources_cleared: boolean
}

export interface RestoreStatus {
  id?: string
  state: RestoreState
  step?: string
  done?: number
  total?: number
  summary?: RestoreSummary
  error?: { code: string; args?: Record<string, unknown> }
  /** Après un échec : l'instance a-t-elle déjà basculé sur l'archive ? */
  changed?: boolean
  health_ok?: boolean
  recovered?: boolean
  review?: RestoreReview
}

/** L'archive part telle quelle, corps brut et non multipart : le serveur l'écrit sur le
 * disque au fil de l'eau, sans la décoder (une archive de plusieurs Go). */
async function restoreUpload(file: File): Promise<{ id: string }> {
  const response = await send(`${RESTORE_URL}/upload`, {
    method: 'POST',
    body: file,
    headers: { 'Content-Type': 'application/zip' },
  })
  const body = await readJson(response)
  if (!response.ok) throw new ApiRequestError(apiErrorBody(body, response.status), response.status)
  return body as { id: string }
}

/** Les genres de diagramme qui portent des tags gouvernés (segment de leur route). */
export type CartoTaggedKind = 'modeles' | 'sequences' | 'processus' | 'decisions'

/** Une personne qui peut être taguée sur une remarque (epic « Remarques »). */
export interface RemarkPerson {
  id: string
  label: string
  email: string
}

/** Un message de la conversation d'une remarque ; le premier est son texte. */
export interface RemarkMessage {
  id: string
  author: { id: string | null; label: string }
  /** Écrit par un agent pour le compte de l'auteur (ticket 6 de l'epic). */
  by_agent: boolean
  /** Le nom de cet agent ; null pour un message écrit par la personne elle-même. */
  agent_label: string | null
  /** `message` : un message écrit ; `resolved` / `reopened` : message système (la remarque
   * résolue ou rouverte par `author`, à `created_at`), sans texte ; `object_deleted` /
   * `property_deleted` (ticket 5) : résolue parce qu'une publication a supprimé l'objet ou
   * la propriété visée, sans auteur. */
  kind: 'message' | 'resolved' | 'reopened' | 'object_deleted' | 'property_deleted'
  body: string
  created_at: string
}

/** Une remarque posée sur un objet publié (`path`, relatif à la racine de l'espace), ou
 * sur une de ses propriétés (`property_path`, chemin dans l'objet). */
export interface RemarkSummary {
  id: string
  space_id: string
  path: string
  property_path: string | null
  visibility: 'public' | 'private'
  author: { id: string | null; label: string }
  created_at: string
  last_activity_at: string
  /** Posé par « Résoudre » (ticket 3 de l'epic) ; null : ouverte. */
  resolved_at: string | null
  /** Qui l'a résolue ; null : ouverte, compte disparu, ou résolue par une publication. */
  resolved_by: { id: string; label: string } | null
  /** Orpheline depuis cette date (ticket 5) : l'objet ou la propriété visés ne sont plus
   * trouvés dans le contenu publié ; null : trouvés. */
  orphaned_at: string | null
  recipients: RemarkPerson[]
  message_count: number
  /** Le texte de la remarque (son premier message). */
  text: string
}

export interface RemarkDetail extends RemarkSummary {
  messages: RemarkMessage[]
  /** La personne peut résoudre et rouvrir (auteur ou destinataire). */
  can_resolve: boolean
}

/** Une remarque de l'espace, pour qui l'administre (« Réglages », ticket 5 de l'epic) :
 * privée ou non, avec son état. */
export interface AdminRemark extends RemarkSummary {
  state: 'open' | 'resolved' | 'orphan'
}

/** Une remarque où l'on est tagué, dans « Mes remarques » (ticket 4 de l'epic). */
export interface MyRemark {
  id: string
  space: { id: string; name: string }
  path: string
  property_path: string | null
  visibility: 'public' | 'private'
  author: { id: string | null; label: string }
  created_at: string
  last_activity_at: string
  resolved_at: string | null
  /** Ouverte, résolue (ticket 3), orpheline (ticket 5 : l'objet n'est plus trouvé). */
  state: 'open' | 'resolved' | 'orphan'
  /** Un message d'un autre est arrivé depuis la dernière ouverture. */
  unread: boolean
  message_count: number
  text: string
  /** L'objet visé et l'adresse de sa fiche ; null s'il n'est plus trouvé. */
  object: { name: string; url: string } | null
}

export interface RemarkInput {
  branch_id: string
  path: string
  property_path: string | null
  visibility: 'public' | 'private'
  text: string
  recipients: string[]
}

function connectionBase(kind: 'forge' | 'database'): string {
  return kind === 'forge' ? '/api/connections' : '/api/db-connections'
}

export const api = {
  /** Télécharger un fichier rendu par une route de branche (les adresses `…Url` ci-dessous),
   * dans la vue choisie au moment du clic : `BranchDownloadLink`. */
  downloadBranchFile: (path: string) => apiGetFile(path),
  getLicences: () => apiFetch<{ server: LicenceFile | null }>('/api/licences'),
  getAbout: () => apiFetch<AboutInfo>('/api/about'),
  // Fichier statique produit au build de l'image de l'interface, servi à côté du bundle.
  // Absent (développement) : le serveur de dev renvoie la page de l'application, illisible
  // en JSON — la page dit alors que la liste n'est pas produite ici.
  getInterfaceLicences: async (): Promise<LicenceFile | null> => {
    try {
      const data = await apiFetch<LicenceFile>('/licences-interface.json')
      return Array.isArray(data?.components) ? data : null
    } catch {
      return null
    }
  },
  session: () => apiFetch<SessionState>('/api/session'),
  // Ticket 27392178 : la culture du compte, à la place de la langue.
  setCulture: (culture: string) =>
    apiFetch<{ ok: boolean }>('/api/session/culture', {
      method: 'PUT',
      body: JSON.stringify({ culture }),
    }),
  setup: (email: string, password: string) =>
    apiFetch<{ user: SessionUser }>('/api/setup', {
      method: 'POST',
      body: JSON.stringify({ email, password }),
    }),
  login: (email: string, password: string) =>
    apiFetch<{ user: SessionUser }>('/api/login', {
      method: 'POST',
      body: JSON.stringify({ email, password }),
    }),
  logout: () => apiFetch<{ ok: boolean }>('/api/logout', { method: 'POST' }),
  // Page de bienvenue (ticket def81316) : toujours le compte de la session.
  getWelcome: () => apiFetch<WelcomeState>('/api/me/bienvenue'),
  markWelcomeSeen: () => apiFetch<{ ok: boolean }>('/api/me/bienvenue/vue', { method: 'POST' }),
  publicConnectors: () => apiFetch<LoginConnector[]>('/api/auth/connectors'),
  // Premier temps de la connexion : quoi demander ensuite pour cet email.
  analyzeLoginEmail: (email: string) =>
    apiFetch<{ next: 'password' | 'oidc' | 'password_oidc'; connectors: LoginConnector[] }>(
      '/api/auth/login/analyze',
      { method: 'POST', body: JSON.stringify({ email }) },
    ),

  // Serveur de mail Listmonk (epic Inscription, ticket 97b00ec2).
  getMailServer: () => apiFetch<MailServer>('/api/mail/server'),
  saveMailServer: (body: MailServerBody) =>
    apiFetch<MailServer>('/api/mail/server', { method: 'PUT', body: JSON.stringify(body) }),
  testMailServer: (body: MailServerBody) =>
    apiFetch<{ ok: boolean }>('/api/mail/server/test', { method: 'POST', body: JSON.stringify(body) }),
  syncMailTemplates: () =>
    apiFetch<MailServer & { created: number; updated: number }>('/api/mail/templates/sync', { method: 'POST' }),
  listMailTemplates: () => apiFetch<MailTemplateList>('/api/mail/templates'),
  getMailTemplate: (message: string, language: string) =>
    apiFetch<MailTemplateDetail>(`/api/mail/templates/${encodeURIComponent(message)}/${encodeURIComponent(language)}`),
  sendTestMail: (to: string) =>
    apiFetch<{ ok: boolean }>('/api/mail/test', { method: 'POST', body: JSON.stringify({ to }) }),
  // Compagnons (epic « Compagnons ») : back-office (ticket b4ebfb45) et compagnons proposés.
  getCompanionsAdmin: () => apiFetch<CompanionsAdmin>('/api/admin/companions'),
  saveCompanionSettings: (
    id: string,
    body: { client_id: string; secret_slug: string | null; turn_idle_minutes?: number; queue_max?: number },
  ) =>
    apiFetch<CompanionsAdmin>(`/api/admin/companions/${encodeURIComponent(id)}/settings`, {
      method: 'PUT',
      body: JSON.stringify(body),
    }),
  setCompanionAcceptance: (id: string, accepted: boolean) =>
    apiFetch<CompanionsAdmin>(`/api/admin/companions/${encodeURIComponent(id)}/acceptance`, {
      method: 'PUT',
      body: JSON.stringify({ accepted }),
    }),
  // Catalogue des rôles d'agent (ticket 35bdf5ea), section du back-office des compagnons.
  getCompanionRoles: () => apiFetch<CompanionRolesAdmin>('/api/admin/companion-roles'),
  getCompanionRole: (id: string) => apiFetch<CompanionRole>(`/api/admin/companion-roles/${encodeURIComponent(id)}`),
  createCompanionRole: (body: CompanionRoleInput) =>
    apiFetch<CompanionRole>('/api/admin/companion-roles', { method: 'POST', body: JSON.stringify(body) }),
  updateCompanionRole: (id: string, body: CompanionRoleInput) =>
    apiFetch<CompanionRole>(`/api/admin/companion-roles/${encodeURIComponent(id)}`, {
      method: 'PUT',
      body: JSON.stringify(body),
    }),
  deleteCompanionRole: (id: string) =>
    apiFetch<{ ok: boolean; users: number }>(`/api/admin/companion-roles/${encodeURIComponent(id)}`, {
      method: 'DELETE',
    }),
  // Connexions de modèles (ticket 4c851115), section du back-office des compagnons.
  getCompanionConnections: () => apiFetch<CompanionConnectionsAdmin>('/api/admin/companion-connections'),
  createCompanionConnection: (body: CompanionConnectionInput) =>
    apiFetch<CompanionConnection>('/api/admin/companion-connections', { method: 'POST', body: JSON.stringify(body) }),
  updateCompanionConnection: (id: string, body: CompanionConnectionInput) =>
    apiFetch<CompanionConnection>(`/api/admin/companion-connections/${encodeURIComponent(id)}`, {
      method: 'PUT',
      body: JSON.stringify(body),
    }),
  deleteCompanionConnection: (id: string) =>
    apiFetch<{ ok: boolean }>(`/api/admin/companion-connections/${encodeURIComponent(id)}`, { method: 'DELETE' }),
  probeCompanionConnection: (body: CompanionConnectionProbe) =>
    apiFetch<{ models: AnnouncedModel[] }>('/api/admin/companion-connections/models', {
      method: 'POST',
      body: JSON.stringify(body),
    }),
  // Règles de choix du moteur (ticket ecde63ad), section du back-office des compagnons.
  getCompanionChoiceRules: () => apiFetch<CompanionChoiceRulesAdmin>('/api/admin/companion-choice-rules'),
  saveCompanionChoiceRule: (body: CompanionChoiceRuleInput) =>
    apiFetch<CompanionChoiceRulesAdmin>('/api/admin/companion-choice-rules', {
      method: 'PUT',
      body: JSON.stringify(body),
    }),
  deleteCompanionChoiceRule: (id: string) =>
    apiFetch<{ ok: boolean }>(`/api/admin/companion-choice-rules/${encodeURIComponent(id)}`, { method: 'DELETE' }),
  getCompanions: () => apiFetch<CompanionAvailable[]>('/api/companions'),
  getMyCompanions: () => apiFetch<MyCompanions>('/api/me/companions'),
  // Moteur du volet (ticket 9ab86ed6) : toujours le choix de la personne connectée.
  getMyCompanionChoice: () => apiFetch<CompanionEngineChoice>('/api/me/companion-choice'),
  saveMyCompanionChoice: (body: CompanionEngineChoiceInput) =>
    apiFetch<CompanionEngineChoice>('/api/me/companion-choice', { method: 'PUT', body: JSON.stringify(body) }),
  getCompanionConnectionModels: (connectionId: string) =>
    apiFetch<{ models: AnnouncedModel[] }>(
      `/api/me/companion-choice/connections/${encodeURIComponent(connectionId)}/models`,
    ),
  /** Modèles qu'un moteur propose lui-même à la personne connectée (Copilot, ticket 6f84fe9f). */
  getCompanionEngineModels: (companionId: string) =>
    apiFetch<{ models: AnnouncedModel[] }>(
      `/api/me/companion-choice/companions/${encodeURIComponent(companionId)}/models`,
    ),
  setMyCompanionProfile: (id: string, agentProfileId: string | null) =>
    apiFetch<MyCompanions>(`/api/me/companions/${encodeURIComponent(id)}/agent-profile`, {
      method: 'PUT',
      body: JSON.stringify({ agent_profile_id: agentProfileId }),
    }),
  unlinkMyCompanion: (id: string) =>
    apiFetch<void>(`/api/me/companions/${encodeURIComponent(id)}`, { method: 'DELETE' }),
  // Personnalisation du compagnon (ticket 89ec7140) : toujours celle de la personne connectée.
  getMyCompanionPersonalization: () => apiFetch<CompanionPersonalization>('/api/me/companion-personalization'),
  saveMyCompanionPersonalization: (body: CompanionPersonalizationInput) =>
    apiFetch<CompanionPersonalization>('/api/me/companion-personalization', {
      method: 'PATCH',
      body: JSON.stringify(body),
    }),
  // Skills des compagnons (ticket e79a0079) : le catalogue du back-office, où
  // l'administrateur valide ou refuse les propositions, puis mes propres propositions.
  getCompanionSkills: () => apiFetch<CompanionSkillsAdmin>('/api/admin/companion-skills'),
  getCompanionSkill: (id: string) => apiFetch<CompanionSkill>(`/api/admin/companion-skills/${encodeURIComponent(id)}`),
  createCompanionSkill: (body: CompanionSkillInput) =>
    apiFetch<CompanionSkill>('/api/admin/companion-skills', { method: 'POST', body: JSON.stringify(body) }),
  updateCompanionSkill: (id: string, body: CompanionSkillInput) =>
    apiFetch<CompanionSkill>(`/api/admin/companion-skills/${encodeURIComponent(id)}`, {
      method: 'PUT',
      body: JSON.stringify(body),
    }),
  // Import des rôles et skills depuis des dépôts : les TOC à lire, puis leur lecture.
  getCompanionImportSources: () => apiFetch<CompanionImportSources>('/api/admin/companion-import/sources'),
  addCompanionImportSource: (body: CompanionImportSourceInput) =>
    apiFetch<CompanionImportSource>('/api/admin/companion-import/sources', {
      method: 'POST',
      body: JSON.stringify(body),
    }),
  deleteCompanionImportSource: (id: string) =>
    apiFetch<{ ok: boolean }>(`/api/admin/companion-import/sources/${encodeURIComponent(id)}`, {
      method: 'DELETE',
    }),
  readCompanionImport: (kind: 'roles' | 'skills') =>
    apiFetch<CompanionImportReading>(`/api/admin/companion-import/${kind}`),
  deleteCompanionSkill: (id: string) =>
    apiFetch<{ ok: boolean; users: number }>(`/api/admin/companion-skills/${encodeURIComponent(id)}`, {
      method: 'DELETE',
    }),
  decideCompanionSkill: (id: string, body: CompanionSkillDecision) =>
    apiFetch<CompanionSkill>(`/api/admin/companion-skills/${encodeURIComponent(id)}/decision`, {
      method: 'POST',
      body: JSON.stringify(body),
    }),
  getMyCompanionSkillProposals: () => apiFetch<CompanionSkillProposals>('/api/me/companion-skill-proposals'),
  proposeCompanionSkill: (body: CompanionSkillInput) =>
    apiFetch<CompanionSkillProposal>('/api/me/companion-skill-proposals', {
      method: 'POST',
      body: JSON.stringify(body),
    }),
  reproposeCompanionSkill: (id: string, body: CompanionSkillInput) =>
    apiFetch<CompanionSkillProposal>(`/api/me/companion-skill-proposals/${encodeURIComponent(id)}`, {
      method: 'PUT',
      body: JSON.stringify(body),
    }),
  withdrawCompanionSkillProposal: (id: string) =>
    apiFetch<void>(`/api/me/companion-skill-proposals/${encodeURIComponent(id)}`, { method: 'DELETE' }),
  /** Départ du flux OAuth : une navigation du navigateur, pas un appel JSON. */
  companionLinkUrl: (id: string) => `/api/companions/${encodeURIComponent(id)}/oauth/start`,
  // Une conversation par espace (ticket b8198b6f) ; null : la personne n'en voit aucun.
  getCompanionConversation: (id: string, spaceId: string | null) =>
    apiFetch<CompanionConversation>(companionConversationUrl(id, spaceId)),
  clearCompanionConversation: (id: string, spaceId: string | null) =>
    apiFetch<void>(companionConversationUrl(id, spaceId), { method: 'DELETE' }),
  streamCompanionMessage,
  streamCompanionTurn,
  getCompanionTurn: (id: string, clientTurnId?: string) =>
    apiFetch<CompanionTurnState>(
      `/api/companions/${encodeURIComponent(id)}/turn${clientTurnId ? `?client_turn_id=${encodeURIComponent(clientTurnId)}` : ''}`,
    ),
  decideCompanionWrite: (id: string, callId: string, accepted: boolean) =>
    apiFetch<void>(`/api/companions/${encodeURIComponent(id)}/confirmations/${encodeURIComponent(callId)}`, {
      method: 'POST',
      body: JSON.stringify({ accepted }),
    }),
  // Paramétrage des inscriptions (epic Inscription, ticket 1061cd69).
  getSignupSettings: () => apiFetch<SignupSettings>('/api/signup/settings'),
  getSignupConfigs: () => apiFetch<SignupConfigs>('/api/signup/configs'),
  saveSignupConfigs: (configs: SignupConfigBody[]) =>
    apiFetch<SignupConfigs>('/api/signup/configs', { method: 'PUT', body: JSON.stringify({ configs }) }),
  saveSignupSettings: (body: SignupSettingsBody) =>
    apiFetch<SignupSettings>('/api/signup/settings', { method: 'PUT', body: JSON.stringify(body) }),
  getSignupOptions: () => apiFetch<{ inscription: boolean; mot_de_passe_oublie: boolean }>('/api/auth/signup-options'),
  // Écrans publics de l'epic Inscription (tickets e932a493 et cdd479c6).
  signup: (body: { email: string; display_name: string; password: string; language: string }) =>
    apiFetch<{ ok: boolean }>('/api/auth/signup', { method: 'POST', body: JSON.stringify(body) }),
  confirmSignup: (token: string) =>
    apiFetch<{ ok: boolean; email: string }>('/api/auth/signup/confirm', { method: 'POST', body: JSON.stringify({ token }) }),
  forgotPassword: (email: string) =>
    apiFetch<{ ok: boolean }>('/api/auth/password/forgot', { method: 'POST', body: JSON.stringify({ email }) }),
  checkResetToken: (token: string) =>
    apiFetch<{ valid: boolean }>('/api/auth/password/check', { method: 'POST', body: JSON.stringify({ token }) }),
  resetPassword: (token: string, password: string) =>
    apiFetch<{ ok: boolean }>('/api/auth/password/reset', { method: 'POST', body: JSON.stringify({ token, password }) }),
  // Les secrets sans propriétaire, gérés par l'administrateur des secrets.
  listSecrets: (category?: string) =>
    apiFetch<SecretCatalog & { secrets: (SecretRow & { used_by: number })[] }>(
      `/api/secrets${category ? `?category=${encodeURIComponent(category)}` : ''}`,
    ),
  createSecret: (body: SecretCreateBody) =>
    apiFetch<SecretCreated>('/api/secrets', { method: 'POST', body: JSON.stringify(body) }),
  replaceSecretValue: (slug: string, value: string, username?: string) =>
    apiFetch(`/api/secrets/${encodeURIComponent(slug)}/value`, {
      method: 'PUT',
      body: secretValueBody(value, username),
    }),
  updateSecretLabel: (slug: string, label: string) =>
    apiFetch(`/api/secrets/${encodeURIComponent(slug)}/label`, {
      method: 'PUT',
      body: JSON.stringify({ label }),
    }),
  deleteSecret: (slug: string) =>
    apiFetch(`/api/secrets/${encodeURIComponent(slug)}`, { method: 'DELETE' }),
  // « Mes secrets » (ticket 8b109524) : ceux de la personne connectée, sans capacité.
  listMySecrets: () => apiFetch<SecretCatalog & { secrets: SecretRow[] }>('/api/me/secrets'),
  createMySecret: (body: SecretCreateBody) =>
    apiFetch<SecretCreated>('/api/me/secrets', { method: 'POST', body: JSON.stringify(body) }),
  replaceMySecretValue: (slug: string, value: string, username?: string) =>
    apiFetch(`/api/me/secrets/${encodeURIComponent(slug)}/value`, {
      method: 'PUT',
      body: secretValueBody(value, username),
    }),
  updateMySecretLabel: (slug: string, label: string) =>
    apiFetch(`/api/me/secrets/${encodeURIComponent(slug)}/label`, {
      method: 'PUT',
      body: JSON.stringify({ label }),
    }),
  deleteMySecret: (slug: string) =>
    apiFetch(`/api/me/secrets/${encodeURIComponent(slug)}`, { method: 'DELETE' }),
  /** Les secrets qu'un écran propose au choix (ticket 8b109524). `usage` « person » : pour un
   * usage fait au nom de la personne (les siens, les secrets partagés et, pour l'administrateur,
   * les secrets sans propriétaire) ; « application » : pour un objet réglé en administration,
   * qui ne prend qu'un secret sans propriétaire (les mêmes, sans les siens). */
  listSecretChoices: (category?: string, usage: 'person' | 'application' = 'person') =>
    apiFetch<SecretCatalog & { secrets: (SecretRow & { mine: boolean })[] }>(
      `/api/me/secrets/choices?usage=${usage}${category ? `&category=${encodeURIComponent(category)}` : ''}`,
    ),

  listConnections: () =>
    apiFetch<{ connections: Connection[] }>('/api/connections'),
  listForges: () =>
    apiFetch<{ forges: ForgeSpec[] }>('/api/connections/forges'),
  listConnectionRepositories: (id: string) =>
    apiFetch<{ repositories: { full_name: string; url: string; clone_url: string }[]; total: number }>(
      `/api/connections/${id}/repositories`,
    ),
  listDbConnections: () =>
    apiFetch<{ connections: DbConnectionItem[] }>('/api/db-connections'),
  listDbEngines: () =>
    apiFetch<{ engines: DbEngineSpec[] }>('/api/db-connections/engines'),
  createDbConnection: (body: {
    label: string
    slug: string
    engine: string
    params: Record<string, string>
    secret_slug: string
    space_id: string
  }) => apiFetch<DbConnectionItem>('/api/db-connections', { method: 'POST', body: JSON.stringify(body) }),
  /** Ticket 88bc0595 : les espaces où je peux déclarer une connexion personnelle. */
  listConnectionSpaces: () => apiFetch<{ spaces: ConnectionSpace[] }>('/api/connections/spaces'),
  /** Pour rattacher une connexion d'avant : les espaces de son propriétaire. */
  listAttachableSpaces: (kind: 'forge' | 'database', id: string) =>
    apiFetch<{ spaces: ConnectionSpace[] }>(`${connectionBase(kind)}/${id}/spaces`),
  attachConnectionSpace: (kind: 'forge' | 'database', id: string, spaceId: string) =>
    apiFetch(`${connectionBase(kind)}/${id}/space`, {
      method: 'POST',
      body: JSON.stringify({ space_id: spaceId }),
    }),
  testDbConnection: (id: string) =>
    apiFetch<DbConnectionItem>(`/api/db-connections/${id}/test`, { method: 'POST' }),
  deleteDbConnection: (id: string, deleteSecret = false) =>
    apiFetch(`/api/db-connections/${id}?delete_secret=${deleteSecret}`, { method: 'DELETE' }),
  /** Salesforce (ticket 8f6ce237) : l'adresse de retour OAuth à déclarer dans l'External
   * Client App, et les portées demandées. */
  salesforceSetup: () =>
    apiFetch<{ callback_url: string; scopes: string[]; api_version: string }>(
      '/api/db-connections/salesforce/setup',
    ),
  /** Ouvre le parcours « connexion utilisateur » : rend l'adresse, chez Salesforce, où
   * envoyer le navigateur. `reconnect` : reconnecter une connexion existante. */
  startSalesforceOAuth: (body: {
    label?: string
    slug?: string
    domain?: string
    client_id?: string
    secret_slug?: string
    reconnect?: string
    space_id?: string
  }) =>
    apiFetch<{ url: string }>('/api/db-connections/salesforce/oauth/start', {
      method: 'POST',
      body: JSON.stringify(body),
    }),
  createConnection: (body: {
    label: string
    slug: string
    forge: string
    url: string
    secret_slug: string
    space_id: string
  }) =>
    apiFetch<Connection>('/api/connections', { method: 'POST', body: JSON.stringify(body) }),
  updateConnection: (id: string, body: { label: string; url: string; secret_slug: string }) =>
    apiFetch<Connection>(`/api/connections/${id}`, { method: 'PUT', body: JSON.stringify(body) }),
  testConnection: (id: string) =>
    apiFetch<Connection>(`/api/connections/${id}/test`, { method: 'POST' }),
  deleteConnection: (id: string, deleteSecret = false) =>
    apiFetch(`/api/connections/${id}?delete_secret=${deleteSecret}`, { method: 'DELETE' }),

  listSpaces: () => apiFetch<{ spaces: GitSpace[] }>('/api/spaces'),
  mySpaceCapabilities: (spaceId: string) =>
    apiFetch<{ capabilities: string[] }>(`/api/spaces/${spaceId}/me`),
  /** Une publication a-t-elle déjà été fusionnée dans l'espace, par n'importe qui ? */
  spacePublished: (spaceId: string) => apiFetch<{ published: boolean }>(`/api/spaces/${spaceId}/published`),
  // Remarques (epic « Remarques », ticket 1) : hors du chemin d'une branche, une remarque
  // n'est pas une écriture du brouillon.
  listRemarks: (spaceId: string, path: string) =>
    apiFetch<{ remarks: RemarkSummary[] }>(`/api/spaces/${spaceId}/remarks?path=${encodeURIComponent(path)}`),
  remarkTarget: (spaceId: string, branchId: string, path: string) =>
    apiFetch<{ published: boolean; recipients: RemarkPerson[] }>(
      `/api/spaces/${spaceId}/remarks/target?branch_id=${encodeURIComponent(branchId)}&path=${encodeURIComponent(path)}`,
    ),
  remarkPeople: (spaceId: string, path: string, q: string) =>
    apiFetch<{ people: RemarkPerson[] }>(
      `/api/spaces/${spaceId}/remarks/people?path=${encodeURIComponent(path)}&q=${encodeURIComponent(q)}`,
    ),
  createRemark: (spaceId: string, input: RemarkInput) =>
    apiFetch<RemarkDetail>(`/api/spaces/${spaceId}/remarks`, { method: 'POST', body: JSON.stringify(input) }),
  getRemark: (spaceId: string, remarkId: string) =>
    apiFetch<RemarkDetail>(`/api/spaces/${spaceId}/remarks/${remarkId}`),
  setRemarkResolved: (spaceId: string, remarkId: string, resolved: boolean) =>
    apiFetch<RemarkDetail>(`/api/spaces/${spaceId}/remarks/${remarkId}/${resolved ? 'resolve' : 'reopen'}`, {
      method: 'POST',
    }),
  markRemarkRead: (spaceId: string, remarkId: string) =>
    apiFetch<void>(`/api/spaces/${spaceId}/remarks/${remarkId}/read`, { method: 'POST' }),
  myRemarks: () => apiFetch<{ remarks: MyRemark[]; unread: number }>('/api/me/remarks'),
  spaceRemarks: (spaceId: string, state: string) =>
    apiFetch<{ remarks: AdminRemark[]; truncated: boolean }>(
      `/api/spaces/${spaceId}/remarks-admin?state=${encodeURIComponent(state)}`,
    ),
  spaceRemark: (spaceId: string, remarkId: string) =>
    apiFetch<AdminRemark & { messages: RemarkMessage[] }>(`/api/spaces/${spaceId}/remarks-admin/${remarkId}`),
  resolveSpaceRemark: (spaceId: string, remarkId: string) =>
    apiFetch<AdminRemark & { messages: RemarkMessage[] }>(`/api/spaces/${spaceId}/remarks-admin/${remarkId}/resolve`, {
      method: 'POST',
    }),
  myUnreadRemarks: () => apiFetch<{ count: number }>('/api/me/remarks/unread'),
  replyToRemark: (spaceId: string, remarkId: string, text: string) =>
    apiFetch<RemarkMessage>(`/api/spaces/${spaceId}/remarks/${remarkId}/messages`, {
      method: 'POST',
      body: JSON.stringify({ text }),
    }),
  myCredential: (spaceId: string) =>
    apiFetch<PersonalCredential>(`/api/me/credentials?space_id=${encodeURIComponent(spaceId)}`),
  setMyCredential: (id: string, value: string) =>
    apiFetch<PersonalCredential>(`/api/me/credentials/${id}`, {
      method: 'PUT',
      body: JSON.stringify({ value }),
    }),
  testMyCredential: (id: string, spaceId: string) =>
    apiFetch<PersonalCredential>(`/api/me/credentials/${id}/test`, {
      method: 'POST',
      body: JSON.stringify({ space_id: spaceId }),
    }),
  listSpaceTeams: (spaceId: string) => apiFetch<{ teams: SpaceTeam[] }>(`/api/spaces/${spaceId}/teams`),
  attachSpaceTeam: (spaceId: string, teamId: string, profileId: string) =>
    apiFetch<{ teams: SpaceTeam[] }>(`/api/spaces/${spaceId}/teams/${teamId}`, {
      method: 'PUT',
      body: JSON.stringify({ profile_id: profileId }),
    }),
  detachSpaceTeam: (spaceId: string, teamId: string) =>
    apiFetch(`/api/spaces/${spaceId}/teams/${teamId}`, { method: 'DELETE' }),
  // Administration de l'espace et droit de le supprimer, par personne (ticket 19a24032).
  listSpaceRights: (spaceId: string) => apiFetch<{ rights: SpaceUserRight[] }>(`/api/spaces/${spaceId}/rights`),
  listAbandonedBranches: (spaceId: string) =>
    apiFetch<{ branches: AbandonedBranch[]; truncated: boolean }>(`/api/spaces/${spaceId}/abandoned-branches`),
  deleteAbandonedBranch: (spaceId: string, branch: string) =>
    apiFetch<{ branch: string; deleted: boolean; closed_pull_requests: string[] }>(
      `/api/spaces/${spaceId}/abandoned-branches/delete`,
      { method: 'POST', body: JSON.stringify({ branch }) },
    ),
  grantSpaceRight: (spaceId: string, email: string, right: string) =>
    apiFetch<{ rights: SpaceUserRight[] }>(`/api/spaces/${spaceId}/rights`, {
      method: 'POST',
      body: JSON.stringify({ email, right }),
    }),
  revokeSpaceRight: (spaceId: string, userId: string, right: string) =>
    apiFetch(`/api/spaces/${spaceId}/rights/${userId}/${right}`, { method: 'DELETE' }),
  // Connexions de l'espace (ticket bafcd5de) : gérées par qui administre l'espace,
  // vues et testées par qui y déclare des sources. Le secret s'écrit, jamais ne se relit.
  listSpaceConnections: (spaceId: string) => apiFetch<SpaceConnections>(`/api/spaces/${spaceId}/connections`),
  /** Ce que lit une connexion de l'espace, pour le formulaire d'une source (ticket d6c0e8f2). */
  listSpaceForgeRepositories: (spaceId: string, id: string) =>
    apiFetch<{ repositories: { full_name: string; url: string; clone_url: string }[]; total: number }>(
      `/api/spaces/${spaceId}/connections/forges/${id}/repositories`,
    ),
  listSpaceForgeBranches: (spaceId: string, id: string, repo: string) =>
    apiFetch<{ branches: string[]; default: string }>(
      `/api/spaces/${spaceId}/connections/forges/${id}/branches?repo=${encodeURIComponent(repo)}`,
    ),
  listSpaceDbSchemas: (spaceId: string, id: string, database: string) =>
    apiFetch<{ schemas: { name: string; tables: number }[] }>(
      `/api/spaces/${spaceId}/connections/databases/${id}/schemas?database=${encodeURIComponent(database)}`,
    ),
  // Ticket 8871061f : les environnements de déploiement d'un compte dbt Cloud de l'espace.
  listSpaceDbtEnvironments: (spaceId: string, id: string) =>
    apiFetch<{ environments: DbtEnvironment[] }>(
      `/api/spaces/${spaceId}/connections/databases/${id}/dbt-environments`,
    ),
  listSpaceConnectionKinds: (spaceId: string) =>
    apiFetch<{ forges: ForgeSpec[]; engines: DbEngineSpec[] }>(`/api/spaces/${spaceId}/connections/kinds`),
  createSpaceForge: (
    spaceId: string,
    body: { label: string; slug: string; forge: string; url: string; secret: string; feed_secret?: string },
  ) =>
    apiFetch<SpaceForgeConnection>(`/api/spaces/${spaceId}/connections/forges`, {
      method: 'POST',
      body: JSON.stringify(body),
    }),
  updateSpaceForge: (
    spaceId: string,
    id: string,
    body: { label: string; url: string; secret: string; feed_secret?: string; remove_feed_secret?: boolean },
  ) =>
    apiFetch<SpaceForgeConnection>(`/api/spaces/${spaceId}/connections/forges/${id}`, {
      method: 'PUT',
      body: JSON.stringify(body),
    }),
  testSpaceForge: (spaceId: string, id: string) =>
    apiFetch<SpaceForgeConnection>(`/api/spaces/${spaceId}/connections/forges/${id}/test`, { method: 'POST' }),
  deleteSpaceForge: (spaceId: string, id: string) =>
    apiFetch(`/api/spaces/${spaceId}/connections/forges/${id}`, { method: 'DELETE' }),
  createSpaceDatabase: (
    spaceId: string,
    body: { label: string; slug: string; engine: string; params: Record<string, string> } & SpaceSecretInput,
  ) =>
    apiFetch<SpaceDbConnection>(`/api/spaces/${spaceId}/connections/databases`, {
      method: 'POST',
      body: JSON.stringify(body),
    }),
  updateSpaceDatabase: (
    spaceId: string,
    id: string,
    body: { label: string; params: Record<string, string> } & SpaceSecretInput,
  ) =>
    apiFetch<SpaceDbConnection>(`/api/spaces/${spaceId}/connections/databases/${id}`, {
      method: 'PUT',
      body: JSON.stringify(body),
    }),
  testSpaceDatabase: (spaceId: string, id: string) =>
    apiFetch<SpaceDbConnection>(`/api/spaces/${spaceId}/connections/databases/${id}/test`, { method: 'POST' }),
  deleteSpaceDatabase: (spaceId: string, id: string) =>
    apiFetch(`/api/spaces/${spaceId}/connections/databases/${id}`, { method: 'DELETE' }),
  // Connexions d'API de l'espace (ticket 06e4a2f2) : éprouvées par le serveur avant d'être
  // enregistrées ; la suppression est refusée tant qu'un import publié les cite.
  createSpaceApi: (spaceId: string, body: SpaceApiInput & { slug: string }) =>
    apiFetch<SpaceApiConnection>(`/api/spaces/${spaceId}/connections/apis`, {
      method: 'POST',
      body: JSON.stringify(body),
    }),
  updateSpaceApi: (spaceId: string, id: string, body: SpaceApiInput) =>
    apiFetch<SpaceApiConnection>(`/api/spaces/${spaceId}/connections/apis/${id}`, {
      method: 'PUT',
      body: JSON.stringify(body),
    }),
  testSpaceApi: (spaceId: string, id: string) =>
    apiFetch<SpaceApiConnection>(`/api/spaces/${spaceId}/connections/apis/${id}/test`, { method: 'POST' }),
  deleteSpaceApi: (spaceId: string, id: string) =>
    apiFetch(`/api/spaces/${spaceId}/connections/apis/${id}`, { method: 'DELETE' }),
  listBranches: (spaceId: string) =>
    apiFetch<{
      branches: { id: string; label: string; slug: string; kind: string; git_ref: string }[]
      viewed_branch_id: string | null
    }>(`/api/spaces/${spaceId}/branches`),
  // Branche de base : adopter une branche existante (git_ref) OU en créer une (new_ref).
  createBaseBranch: (spaceId: string, body: { git_ref: string } | { new_ref: string }) =>
    apiFetch(`/api/spaces/${spaceId}/branches/base`, {
      method: 'POST',
      body: JSON.stringify(body),
    }),
  listRemoteBranches: (spaceId: string) =>
    apiFetch<{ root: string; branches: { name: string; is_root: boolean; tracked: boolean }[] }>(
      `/api/spaces/${spaceId}/branches/remote`,
    ),
  // Branche fille : son nom git (pas de slug), tirée de la tête de la base.
  createChildBranch: (spaceId: string, newRef: string) =>
    apiFetch(`/api/spaces/${spaceId}/branches/child`, {
      method: 'POST',
      body: JSON.stringify({ new_ref: newRef }),
    }),
  setViewedBranch: (spaceId: string, branchId: string) =>
    apiFetch(`/api/spaces/${spaceId}/branches/viewed`, {
      method: 'PUT',
      body: JSON.stringify({ branch_id: branchId }),
    }),
  listSources: (spaceId: string, branchId: string) =>
    apiFetch<{ sources: SourceItem[] }>(
      `/api/spaces/${spaceId}/branches/${branchId}/sources`,
    ),
  // Surveillance des branches distantes (ticket ccb505f1) : jamais de collecte ni de
  // mise à jour automatique, le signalement seul.
  getSourceWatch: (spaceId: string, branchId: string, slug: string) =>
    apiFetch<BranchWatch>(
      `/api/spaces/${spaceId}/branches/${branchId}/sources/${encodeURIComponent(slug)}/watch`,
    ),
  saveSourceWatch: (spaceId: string, branchId: string, slug: string, body: BranchWatchInput) =>
    apiFetch<BranchWatch>(
      `/api/spaces/${spaceId}/branches/${branchId}/sources/${encodeURIComponent(slug)}/watch`,
      { method: 'PUT', body: JSON.stringify(body) },
    ),
  checkSourceWatch: (spaceId: string, branchId: string, slug: string) =>
    apiFetch<BranchWatch>(
      `/api/spaces/${spaceId}/branches/${branchId}/sources/${encodeURIComponent(slug)}/watch/check`,
      { method: 'POST' },
    ),
  getSpaceWatch: (spaceId: string) => apiFetch<BranchWatch>(`/api/spaces/${spaceId}/watch`),
  saveSpaceWatch: (spaceId: string, body: BranchWatchInput) =>
    apiFetch<BranchWatch>(`/api/spaces/${spaceId}/watch`, {
      method: 'PUT',
      body: JSON.stringify(body),
    }),
  checkSpaceWatch: (spaceId: string) =>
    apiFetch<BranchWatch>(`/api/spaces/${spaceId}/watch/check`, { method: 'POST' }),
  // Geste volontaire : réaligne la copie de l'espace sur sa base distante.
  updateSpaceFromBase: (spaceId: string) =>
    apiFetch<BranchWatch>(`/api/spaces/${spaceId}/watch/update`, { method: 'POST' }),
  listOutdatedWatches: () =>
    apiFetch<{ count: number; watches: OutdatedWatch[] }>('/api/watches/outdated'),
  declareSource: (spaceId: string, branchId: string, body: SourceInput) =>
    apiFetch<SourceItem>(`/api/spaces/${spaceId}/branches/${branchId}/sources`, {
      method: 'POST',
      body: JSON.stringify(body),
    }),
  updateSource: (
    spaceId: string,
    branchId: string,
    slug: string,
    body: Omit<SourceInput, 'slug' | 'type'>,
  ) =>
    apiFetch<SourceItem>(`/api/spaces/${spaceId}/branches/${branchId}/sources/${slug}`, {
      method: 'PUT',
      body: JSON.stringify(body),
    }),
  // Aperçu du nommage des contrats (ticket 02db8d37) : rien n'est écrit.
  previewContractNaming: (
    spaceId: string,
    branchId: string,
    slug: string,
    body: { label: string; contract_naming: ContractNamingSection },
  ) =>
    apiFetch<ContractNamingPreview>(
      `/api/spaces/${spaceId}/branches/${branchId}/sources/${encodeURIComponent(slug)}/contract-naming/preview`,
      { method: 'POST', body: JSON.stringify(body) },
    ),
  // Préréglages de nommage des contrats de l'espace (ticket 369cfbd2).
  listNamingPresets: (spaceId: string, branchId: string) =>
    apiFetch<{ presets: NamingPreset[] }>(`/api/spaces/${spaceId}/branches/${branchId}/contract-naming-presets`),
  /** `create` : un slug déjà pris est refusé (409) ; sinon le préréglage doit exister (404). */
  saveNamingPreset: (spaceId: string, branchId: string, slug: string, body: NamingPresetInput, create: boolean) =>
    apiFetch<NamingPreset>(
      `/api/spaces/${spaceId}/branches/${branchId}/contract-naming-presets/${encodeURIComponent(slug)}${create ? '?create=true' : ''}`,
      { method: 'PUT', body: JSON.stringify(body) },
    ),
  deleteNamingPreset: (spaceId: string, branchId: string, slug: string) =>
    apiFetch<void>(`/api/spaces/${spaceId}/branches/${branchId}/contract-naming-presets/${encodeURIComponent(slug)}`, {
      method: 'DELETE',
    }),
  // Ce qui dépend d'une source, avant de la supprimer (ticket 298a55a5).
  sourceImpacts: (spaceId: string, branchId: string, slug: string) =>
    apiFetch<SourceImpacts>(`/api/spaces/${spaceId}/branches/${branchId}/sources/${encodeURIComponent(slug)}/impacts`),
  // Assets restés sous une source supprimée (ticket 014d0d80).
  listOrphanAssets: (spaceId: string, branchId: string) =>
    apiFetch<{ sources: { source: string; files: string[] }[] }>(
      `/api/spaces/${spaceId}/branches/${branchId}/sources/orphan-assets`,
    ),
  deleteOrphanAssets: (spaceId: string, branchId: string, slug: string) =>
    apiFetch(`/api/spaces/${spaceId}/branches/${branchId}/sources/orphan-assets/${encodeURIComponent(slug)}`, {
      method: 'DELETE',
    }),
  // Raw resté dans un dépôt d'avant l'epic « Raw hors du dépôt de travail » (ticket
  // 1e5b3664) : l'avis de la page Publier, et sa suppression dans le brouillon.
  listLeftoverRaw: (spaceId: string, branchId: string) =>
    apiFetch<LeftoverRaw>(`/api/spaces/${spaceId}/branches/${branchId}/draft/leftover-raw`),
  removeLeftoverRaw: (spaceId: string, branchId: string) =>
    apiFetch<{ removed: number; revision: string | null }>(
      `/api/spaces/${spaceId}/branches/${branchId}/draft/leftover-raw`,
      { method: 'DELETE' },
    ),
  // `convertAssets` : assets dont les datasets de domaine deviennent manuels (ticket
  // f131a8a5) ; vide, la requête est celle d'avant, sans corps.
  deleteSource: (spaceId: string, branchId: string, slug: string, convertAssets: string[] = []) =>
    apiFetch(`/api/spaces/${spaceId}/branches/${branchId}/sources/${slug}`, {
      method: 'DELETE',
      ...(convertAssets.length > 0 ? { body: JSON.stringify({ convert_assets: convertAssets }) } : {}),
    }),
  // Rapport si la collecte finit vite ; sinon l'état « running » (202) à suivre
  // par getCollectStatus — la collecte continue côté serveur.
  collectSource: (spaceId: string, branchId: string, slug: string, force: boolean) =>
    apiFetch<CollectReport | CollectJobStatus>(
      `/api/spaces/${spaceId}/branches/${branchId}/sources/${slug}/collect?force=${force}`,
      { method: 'POST' },
    ),
  getCollectStatus: (spaceId: string, branchId: string, slug: string) =>
    apiFetch<CollectJobStatus>(`/api/spaces/${spaceId}/branches/${branchId}/sources/${slug}/collect`),
  // « Arrêter la collecte » (décision de Gael, ticket 3abe7ca7) : rend l'état une fois la
  // tâche arrêtée ; refus `collect_stop_too_late` si l'inscription a commencé.
  stopCollect: (spaceId: string, branchId: string, slug: string) =>
    apiFetch<CollectJobStatus>(
      `/api/spaces/${spaceId}/branches/${branchId}/sources/${slug}/collect/stop`,
      { method: 'POST' },
    ),
  listSourceScan: (spaceId: string, branchId: string, slug: string) =>
    apiFetch<{ fichiers: ScanFileItem[] }>(
      `/api/spaces/${spaceId}/branches/${branchId}/sources/${slug}/scan`,
    ),
  listRawExplorerSources: (spaceId: string, branchId: string) =>
    apiFetch<{ sources: RawExplorerSource[] }>(
      `/api/spaces/${spaceId}/branches/${branchId}/raw-explorer`,
    ),
  // `family` : compteurs du seul type choisi dans le filtre « Type » (bug d307159a).
  /** Vue « Application » d'une source : modules, dépendances, compteurs, contrats. */
  getRawApplication: (spaceId: string, branchId: string, slug: string) =>
    apiFetch<RawApplication>(`/api/spaces/${spaceId}/branches/${branchId}/raw-explorer/${slug}/application`),
  /** Ancres d'un lien de la vue « Application » (`.view` du module de départ, brouillon). */
  setRawModuleLink: (
    spaceId: string,
    branchId: string,
    slug: string,
    body: { module: string; target: string } & RawLinkAnchors,
  ) =>
    apiFetch<{ module: string; target: string } & RawLinkAnchors>(
      `/api/spaces/${spaceId}/branches/${branchId}/raw-explorer/${slug}/module/link`,
      { method: 'PUT', body: JSON.stringify(body) },
    ),
  /** Mise en page du diagramme de classes centré sur l'objet `file` (ticket d3011223) :
   *  `sources/<source>/views/<clé>.class.yaml`, dans le brouillon. */
  saveRawClassLayout: (spaceId: string, branchId: string, slug: string, file: string, positions: DiagramPositions) =>
    apiFetch<{ positions: DiagramPositions; ignored: string[] }>(
      `/api/spaces/${spaceId}/branches/${branchId}/raw-explorer/${slug}/class-diagram/layout`,
      { method: 'PUT', body: JSON.stringify({ file, positions }) },
    ),
  /** Aperçu d'un module : points d'entrée et méthodes publiques par classe. */
  getRawModule: (spaceId: string, branchId: string, slug: string, file: string) =>
    apiFetch<RawModuleDetail>(
      `/api/spaces/${spaceId}/branches/${branchId}/raw-explorer/${slug}/module?file=${encodeURIComponent(file)}`,
    ),
  getRawExplorerTree: (spaceId: string, branchId: string, slug: string, mode: RawExplorerMode, family = '') =>
    apiFetch<RawExplorerTree>(
      `/api/spaces/${spaceId}/branches/${branchId}/raw-explorer/${slug}/tree?mode=${mode}${family ? `&family=${family}` : ''}`,
    ),
  getRawExplorerFolder: (
    spaceId: string,
    branchId: string,
    slug: string,
    mode: RawExplorerMode,
    path: string,
  ) =>
    apiFetch<RawFolderContent>(
      `/api/spaces/${spaceId}/branches/${branchId}/raw-explorer/${slug}/folder?mode=${mode}&path=${encodeURIComponent(path)}`,
    ),
  getRawObject: (spaceId: string, branchId: string, slug: string, mode: RawExplorerMode, file: string) =>
    apiFetch<RawObjectDetail>(
      `/api/spaces/${spaceId}/branches/${branchId}/raw-explorer/${slug}/object?mode=${mode}&file=${encodeURIComponent(file)}`,
    ),
  // « Copier le schéma » (ticket ef6b04ca) : le schéma rendu autonome, les schémas raw
  // qu'il référence recopiés sous `$defs` ; demandé au clic seulement.
  getRawObjectStandalone: (spaceId: string, branchId: string, slug: string, file: string) =>
    apiFetch<{ file: string; text: string }>(
      `/api/spaces/${spaceId}/branches/${branchId}/raw-explorer/${slug}/object/standalone?file=${encodeURIComponent(file)}`,
    ),
  getRawObjectChanges: (spaceId: string, branchId: string, slug: string, file: string) =>
    apiFetch<RawObjectChanges>(
      `/api/spaces/${spaceId}/branches/${branchId}/raw-explorer/${slug}/object/changes?file=${encodeURIComponent(file)}`,
    ),
  listSpacePlugins: (spaceId: string, branchId: string) =>
    apiFetch<SpacePlugins>(`/api/spaces/${spaceId}/branches/${branchId}/plugins`),
  getRawContract: (spaceId: string, branchId: string, slug: string, path: string) =>
    apiFetch<RawContractDetail>(
      `/api/spaces/${spaceId}/branches/${branchId}/raw-explorer/${slug}/contract?path=${encodeURIComponent(path)}`,
    ),
  // Diagramme collecté et son texte intégral (ticket ee2949c2).
  getRawDiagram: (spaceId: string, branchId: string, slug: string, path: string) =>
    apiFetch<RawDiagramDetail>(
      `/api/spaces/${spaceId}/branches/${branchId}/raw-explorer/${slug}/diagram?path=${encodeURIComponent(path)}`,
    ),
  // Diagrammes collectés cherchés dans l'index des documents (ticket ee2949c2) :
  // titre, éléments nommés et texte, filtres genre / format / source.
  searchRawDiagrams: (
    spaceId: string,
    branchId: string,
    params: { q?: string; kind?: string; format?: string; source?: string },
  ) => {
    const query = new URLSearchParams()
    for (const [key, value] of Object.entries(params)) if (value) query.set(key, value)
    return apiFetch<{ diagrams: IndexedRawDiagram[]; total: number }>(
      `/api/spaces/${spaceId}/branches/${branchId}/raw-explorer/diagrams?${query.toString()}`,
    )
  },
  getRawDocumentContent: (spaceId: string, branchId: string, slug: string, path: string) =>
    apiFetch<{ path: string; title: string; markdown: string }>(
      `/api/spaces/${spaceId}/branches/${branchId}/raw-explorer/${slug}/document/content?path=${encodeURIComponent(path)}`,
    ),
  getRawIncoming: (
    spaceId: string,
    branchId: string,
    slug: string,
    mode: RawExplorerMode,
    file: string,
  ) =>
    apiFetch<{ incoming: RawIncoming[] }>(
      `/api/spaces/${spaceId}/branches/${branchId}/raw-explorer/${slug}/incoming?mode=${mode}&file=${encodeURIComponent(file)}`,
    ),
  getRawGraph: (
    spaceId: string,
    branchId: string,
    slug: string,
    mode: RawExplorerMode,
    file: string,
    depth: number,
  ) =>
    apiFetch<RawGraph>(
      `/api/spaces/${spaceId}/branches/${branchId}/raw-explorer/${slug}/graph?mode=${mode}&depth=${depth}&file=${encodeURIComponent(file)}`,
    ),
  getRawClassDiagram: (
    spaceId: string,
    branchId: string,
    slug: string,
    mode: RawExplorerMode,
    file: string,
    depth: number,
  ) =>
    apiFetch<RawClassDiagram>(
      `/api/spaces/${spaceId}/branches/${branchId}/raw-explorer/${slug}/class-diagram?mode=${mode}&depth=${depth}&file=${encodeURIComponent(file)}`,
    ),
  /** Le JSON Schema d'une classe du diagramme raw, pour le délégué `schemaResolver`. */
  getRawClassSchema: (spaceId: string, branchId: string, slug: string, file: string) =>
    apiFetch<Record<string, unknown>>(
      `/api/spaces/${spaceId}/branches/${branchId}/raw-explorer/${slug}/class-diagram/schema?file=${encodeURIComponent(file)}`,
    ),
  getRawDocument: (spaceId: string, branchId: string, slug: string, mode: RawExplorerMode, path: string) =>
    apiFetch<RawDocumentDetail>(
      `/api/spaces/${spaceId}/branches/${branchId}/raw-explorer/${slug}/document?mode=${mode}&path=${encodeURIComponent(path)}`,
    ),
  searchRawExplorer: (spaceId: string, branchId: string, c: RawSearchCriteria) => {
    const query = new URLSearchParams({ mode: c.mode })
    for (const slug of c.sources) query.append('source', slug)
    for (const v of c.visibilities) query.append('visibility', v)
    const optional: [string, string][] = [
      ['path', c.path],
      ['q', c.q],
      ['tag', c.tag],
      ['kind', c.kind],
      ['badge', c.badge],
      ['family', c.family ?? ''],
    ]
    for (const [key, value] of optional) if (value) query.set(key, value)
    if (c.hideExcluded) query.set('hide_excluded', 'true')
    if (c.changed) query.set('changed', 'true')
    return apiFetch<RawSearchResponse>(
      `/api/spaces/${spaceId}/branches/${branchId}/raw-explorer/search?${query}`,
    )
  },
  listCuration: (spaceId: string, branchId: string, slug: string, showExcluded = false) =>
    apiFetch<{ objects: CurationObjectItem[] }>(
      `/api/spaces/${spaceId}/branches/${branchId}/sources/${slug}/curation?show_excluded=${showExcluded}`,
    ),
  getCurationRules: (spaceId: string, branchId: string, slug: string) =>
    apiFetch<SourceRules>(
      `/api/spaces/${spaceId}/branches/${branchId}/sources/${slug}/curation/rules`,
    ),
  setCurationRules: (spaceId: string, branchId: string, slug: string, rules: TriRule[]) =>
    apiFetch<{ ok: boolean; commit: string | null; rules: TriRule[] }>(
      `/api/spaces/${spaceId}/branches/${branchId}/sources/${slug}/curation/rules`,
      { method: 'PUT', body: JSON.stringify({ rules }) },
    ),
  getCurationObject: (spaceId: string, branchId: string, slug: string, path: string) =>
    apiFetch<CurationObjectDetail>(
      `/api/spaces/${spaceId}/branches/${branchId}/sources/${slug}/curation/object?path=${encodeURIComponent(path)}`,
    ),
  listCurationAssets: (spaceId: string, branchId: string) =>
    apiFetch<{
      sources: { slug: string; label: string }[]
      assets: CurationAssetSummary[]
      schemes: ClassScheme[]
      certifications?: CertificationChoice[]
    }>(`/api/spaces/${spaceId}/branches/${branchId}/curation-assets`),
  /** Assigne (ou retire, vide) le niveau de certification d'un asset (ticket bee7bfb1). */
  certifyAsset: (spaceId: string, branchId: string, slug: string, path: string, certification: string) =>
    apiFetch<{ ok: boolean; commit: string | null }>(
      `/api/spaces/${spaceId}/branches/${branchId}/sources/${slug}/curation/certification`,
      { method: 'PUT', body: JSON.stringify({ path, certification }) },
    ),
  /** Déclare (ou retire, liste vide) la classification de l'asset et de ses champs. */
  classifyAsset: (
    spaceId: string,
    branchId: string,
    slug: string,
    body: { path: string; obj?: Record<string, string[]>; fields?: Record<string, Record<string, string[]>> },
  ) =>
    apiFetch<{ ok: boolean; commit: string | null }>(
      `/api/spaces/${spaceId}/branches/${branchId}/sources/${slug}/curation/classify`,
      { method: 'PUT', body: JSON.stringify(body) },
    ),
  // Gouvernance : espace et branche de l'en-tête (préfixe /api/governance/).
  listInvalidClassifications: () =>
    apiFetch<{ values: InvalidClassification[] }>('/api/governance/classifications/invalid-values'),
  getCurationAsset: (spaceId: string, branchId: string, source: string, path: string) =>
    apiFetch<CurationAssetDetail>(
      `/api/spaces/${spaceId}/branches/${branchId}/curation-assets/asset?source=${encodeURIComponent(source)}&path=${encodeURIComponent(path)}`,
    ),
  getCurationAssetHistory: (spaceId: string, branchId: string, source: string, path: string) =>
    apiFetch<{ commits: { sha: string; author: string; date: string; message: string }[] }>(
      `/api/spaces/${spaceId}/branches/${branchId}/curation-assets/asset/history?source=${encodeURIComponent(source)}&path=${encodeURIComponent(path)}`,
    ),
  /** Écrit les seules clés données (les autres restent telles quelles). */
  describeAsset: (
    spaceId: string,
    branchId: string,
    slug: string,
    body: {
      path: string
      obj?: Partial<EnrichValues>
      fields?: Record<string, Partial<EnrichValues>>
    },
  ) =>
    apiFetch<{ ok: boolean; commit: string | null }>(
      `/api/spaces/${spaceId}/branches/${branchId}/sources/${slug}/curation/enrich`,
      { method: 'PUT', body: JSON.stringify(body) },
    ),
  listLinkTargets: (spaceId: string, branchId: string) =>
    apiFetch<{ referentiels: LinkTarget[]; readonly: boolean }>(
      `/api/spaces/${spaceId}/branches/${branchId}/curation-assets/referentiels`,
    ),
  /** Lie en une fois une propriété et, pour une clé composée, les autres propriétés de la clé. */
  linkReferentiel: (
    spaceId: string,
    branchId: string,
    slug: string,
    body: { path: string; referentiel: string; links: Record<string, string>; replace?: string | null },
  ) =>
    apiFetch<{ ok: boolean; commit: string | null; fields: string[] }>(
      `/api/spaces/${spaceId}/branches/${branchId}/sources/${slug}/curation/referentiel-link`,
      { method: 'PUT', body: JSON.stringify(body) },
    ),
  /** Délie la propriété et tout son groupe. */
  unlinkReferentiel: (spaceId: string, branchId: string, slug: string, path: string, field: string) =>
    apiFetch<{ ok: boolean; commit: string | null; fields: string[] }>(
      `/api/spaces/${spaceId}/branches/${branchId}/sources/${slug}/curation/referentiel-link?path=${encodeURIComponent(path)}&field=${encodeURIComponent(field)}`,
      { method: 'DELETE' },
    ),
  getEnrichment: (spaceId: string, branchId: string, slug: string, path: string) =>
    apiFetch<EnrichView>(
      `/api/spaces/${spaceId}/branches/${branchId}/sources/${slug}/curation/enrichment?path=${encodeURIComponent(path)}`,
    ),
  enrichAsset: (
    spaceId: string,
    branchId: string,
    slug: string,
    // Seules les clés envoyées changent (`obj` nul : l'objet n'est pas touché).
    body: { path: string; obj: Partial<EnrichValues> | null; fields: Record<string, Partial<EnrichValues>> },
  ) =>
    apiFetch<{ ok: boolean; commit: string | null }>(
      `/api/spaces/${spaceId}/branches/${branchId}/sources/${slug}/curation/enrich`,
      { method: 'PUT', body: JSON.stringify(body) },
    ),
  retainAsset: (
    spaceId: string,
    branchId: string,
    slug: string,
    path: string,
    fields: string[] | null,
  ) =>
    apiFetch<{ ok: boolean; commit: string | null; domain_changes?: DomainChange[] }>(
      `/api/spaces/${spaceId}/branches/${branchId}/sources/${slug}/curation/retain`,
      { method: 'POST', body: JSON.stringify({ path, fields }) },
    ),
  retainAssets: (spaceId: string, branchId: string, slug: string, paths: string[]) =>
    apiFetch<{ ok: boolean; commit: string | null; retained: string[]; domain_changes?: DomainChange[] }>(
      `/api/spaces/${spaceId}/branches/${branchId}/sources/${slug}/curation/retain-many`,
      { method: 'POST', body: JSON.stringify({ paths }) },
    ),
  getRawDescendants: (spaceId: string, branchId: string, slug: string, file: string) =>
    apiFetch<{
      descendants: { slug: string; file: string; title: string; retained: boolean }[]
    }>(
      `/api/spaces/${spaceId}/branches/${branchId}/raw-explorer/${slug}/descendants?file=${encodeURIComponent(file)}`,
    ),
  removeAsset: (spaceId: string, branchId: string, slug: string, path: string) =>
    apiFetch<{ ok: boolean; commit: string | null }>(
      `/api/spaces/${spaceId}/branches/${branchId}/sources/${slug}/curation/remove`,
      { method: 'POST', body: JSON.stringify({ path }) },
    ),
  refreshAssets: (
    spaceId: string,
    branchId: string,
    slug: string,
    paths: string[] | null,
  ) =>
    apiFetch<{ ok: boolean; commit: string | null; refreshed: string[]; domain_changes?: DomainChange[] }>(
      `/api/spaces/${spaceId}/branches/${branchId}/sources/${slug}/curation/refresh`,
      { method: 'POST', body: JSON.stringify({ paths }) },
    ),
  getReview: (spaceId: string, branchId: string, slug: string) =>
    apiFetch<ReviewResult>(
      `/api/spaces/${spaceId}/branches/${branchId}/sources/${slug}/curation/review`,
    ),
  applyReview: (spaceId: string, branchId: string, slug: string, body: ReviewApplyBody) =>
    apiFetch<{ ok: boolean; commit: string | null; domain_changes?: DomainChange[] }>(
      `/api/spaces/${spaceId}/branches/${branchId}/sources/${slug}/curation/review/apply`,
      { method: 'POST', body: JSON.stringify(body) },
    ),
  // « Rechercher les contrats » d'une source Git (ticket 56be38c6) : rien n'est
  // écrit dans le brouillon, le dépôt est seulement descendu.
  searchSourceContracts: (spaceId: string, branchId: string, slug: string) =>
    apiFetch<{ contracts: FoundContract[] }>(
      `/api/spaces/${spaceId}/branches/${branchId}/sources/${encodeURIComponent(slug)}/openapi-search`,
      { method: 'POST' },
    ),
  // « Rechercher les diagrammes » d'une source Git (ticket ee2949c2), comme les contrats.
  searchSourceDiagrams: (spaceId: string, branchId: string, slug: string) =>
    apiFetch<{ diagrams: FoundDiagram[] }>(
      `/api/spaces/${spaceId}/branches/${branchId}/sources/${encodeURIComponent(slug)}/diagrams-search`,
      { method: 'POST' },
    ),
  listReferentiels: (spaceId: string, branchId: string) =>
    apiFetch<{ readonly: boolean; referentiels: ReferentielSummary[] }>(
      `/api/spaces/${spaceId}/branches/${branchId}/referentiels`,
    ),
  getReferentiel: (spaceId: string, branchId: string, name: string) =>
    apiFetch<ReferentielDetail>(
      `/api/spaces/${spaceId}/branches/${branchId}/referentiels/${encodeURIComponent(name)}`,
    ),
  // Libellé et slug ; le slug ne change plus ensuite (il nomme le dossier du référentiel).
  createReferentiel: (spaceId: string, branchId: string, body: { label: string; slug: string }) =>
    apiFetch<ReferentielDetail>(`/api/spaces/${spaceId}/branches/${branchId}/referentiels`, {
      method: 'POST',
      body: JSON.stringify(body),
    }),
  getCartoCatalog: (spaceId: string, branchId: string) =>
    apiFetch<CartoCatalog>(`/api/spaces/${spaceId}/branches/${branchId}/cartographie/catalogue`),
  // `view` : la version lue pour un cliché (ticket 1b3f33e3 : les styles des relations de la
  // version publiée, ou de celle qui va l'être), comme `getCartoModelHydrated`.
  listCartoTypes: (spaceId: string, branchId: string, view?: SnapshotSource) =>
    apiFetch<{ readonly: boolean; types: CartoTypeSummary[] }>(
      `/api/spaces/${spaceId}/branches/${branchId}/cartographie/types${view ? `?view=${view}` : ''}`,
    ),
  // Aperçu des vignettes de types au survol (Gael, 13/12/2026).
  getCartoTypesOverview: (spaceId: string, branchId: string) =>
    apiFetch<{ types: Record<string, CartoTypeOverview> }>(
      `/api/spaces/${spaceId}/branches/${branchId}/cartographie/types/-/survol`,
    ),
  // Page « Liaisons » (ticket 12fd37ad) : relations permises et existantes entre les types.
  getCartoLiaisons: (spaceId: string, branchId: string) =>
    apiFetch<CartoLiaisons>(`/api/spaces/${spaceId}/branches/${branchId}/cartographie/liaisons`),
  // Le fichier que créerait l'ajout (chemin et contenu exacts) ; rien n'est écrit.
  previewCartoType: (spaceId: string, branchId: string, body: { label: string; slug: string; archimate: string; details?: CartoDetails; trigram?: string }) =>
    apiFetch<CartoTypePreview>(`/api/spaces/${spaceId}/branches/${branchId}/cartographie/types/apercu`, {
      method: 'POST',
      body: JSON.stringify(body),
    }),
  getCartoType: (spaceId: string, branchId: string, slug: string) =>
    apiFetch<CartoTypeDetail>(`/api/spaces/${spaceId}/branches/${branchId}/cartographie/types/${encodeURIComponent(slug)}`),
  // Libellé et propriétés ajoutées ; le slug et le type ArchiMate sont figés.
  // `categories` absent : celles du fichier d'extension restent (ticket fc3d76ee).
  saveCartoType: (
    spaceId: string,
    branchId: string,
    slug: string,
    schema: Record<string, unknown>,
    categories?: CartoCategories,
    // Ticket 1a0b1abb : absentes, celles du fichier restent ; présentes, elles le
    // remplacent (un lien à clé composée, non éditable, est gardé par le serveur).
    constraints?: CartoConstraint[],
    // Ticket 3846b80d : absents, ceux du fichier restent ; présents, ils le remplacent.
    computed?: CartoComputed[],
    // Ticket 692dcd89 : absentes, celles du fichier restent ; présentes, elles le remplacent.
    relationComputed?: CartoRelationComputed[],
    // Bug dbbb3d31 : vrai, une propriété retirée perd ses valeurs (confirmé à l'écran).
    dropRemoved?: boolean,
    // Ticket cfb749d4 : absentes, celles du fichier restent ; présentes, elles le remplacent.
    hidden?: string[],
    // Ticket 2cdb871a : réglages par propriété (contrôle…) ; absents, ceux du fichier restent.
    proprietes?: Record<string, Record<string, unknown>>,
    // Ticket 7734ac1c : l'identifiant généré ; absent, celui du fichier reste.
    identifiant?: CartoKeyRule,
  ) =>
    apiFetch<CartoTypeDetail & { revision: string | null }>(
      `/api/spaces/${spaceId}/branches/${branchId}/cartographie/types/${encodeURIComponent(slug)}`,
      {
        method: 'PUT',
        body: JSON.stringify({
          schema,
          ...(categories ? { categories } : {}),
          ...(constraints
            ? { constraints: constraints.filter((c) => c.editable !== false).map(({ property, kind, target }) => ({ property, kind, target })) }
            : {}),
          ...(computed ? { computed } : {}),
          ...(relationComputed ? { relation_computed: relationComputed } : {}),
          ...(dropRemoved ? { drop_removed: true } : {}),
          ...(hidden ? { hidden } : {}),
          ...(proprietes ? { proprietes } : {}),
          ...(identifiant ? { identifiant } : {}),
        }),
      },
    ),
  // Ticket 02199190 : la clé que donnerait une règle d'identifiant pour un objet du type
  // (formule absente : celle enregistrée), sans tirer de numéro.
  previewCartoKeyRule: (
    spaceId: string,
    branchId: string,
    slug: string,
    body: { formula?: string; key?: string; object?: { name?: string; documentation?: string; properties?: Record<string, unknown>; source?: string | null; target?: string | null } },
  ) =>
    apiFetch<CartoKeyPreview>(
      `/api/spaces/${spaceId}/branches/${branchId}/cartographie/types/${encodeURIComponent(slug)}/identifiant/apercu`,
      { method: 'POST', body: JSON.stringify(body) },
    ),
  // Ticket f16cdab5 : les valeurs saisies d'une propriété dans les objets du type.
  getCartoPropertyValues: (spaceId: string, branchId: string, slug: string, property: string) =>
    apiFetch<CartoPropertyValues>(
      `/api/spaces/${spaceId}/branches/${branchId}/cartographie/types/${encodeURIComponent(slug)}/proprietes/${encodeURIComponent(property)}/valeurs`,
    ),
  getCartoDisplay: (spaceId: string, branchId: string, slug: string) =>
    apiFetch<CartoDisplay>(
      `/api/spaces/${spaceId}/branches/${branchId}/cartographie/types/${encodeURIComponent(slug)}/affichage`,
    ),
  saveCartoDisplay: (
    spaceId: string,
    branchId: string,
    slug: string,
    property: string,
    rules: { value: string; icon: string; color: string }[],
  ) =>
    apiFetch<CartoDisplay & { revision: string | null }>(
      `/api/spaces/${spaceId}/branches/${branchId}/cartographie/types/${encodeURIComponent(slug)}/affichage/${encodeURIComponent(property)}`,
      { method: 'PUT', body: JSON.stringify({ rules }) },
    ),
  saveCartoViews: (spaceId: string, branchId: string, slug: string, vues: CartoView[]) =>
    apiFetch<{ vues: CartoView[]; revision: string | null }>(
      `/api/spaces/${spaceId}/branches/${branchId}/cartographie/types/${encodeURIComponent(slug)}/vues`,
      { method: 'PUT', body: JSON.stringify({ vues }) },
    ),
  // Les gabarits des producteurs de contenu d'un type et l'arbre du type (epic bc81f597).
  getCartoGabarits: (spaceId: string, branchId: string, slug: string) =>
    apiFetch<{ gabarits: CartoGabarit[]; arbre: CartoGabaritTree }>(
      `/api/spaces/${spaceId}/branches/${branchId}/cartographie/types/${encodeURIComponent(slug)}/gabarits`,
    ),
  saveCartoGabarits: (spaceId: string, branchId: string, slug: string, gabarits: CartoGabarit[]) =>
    apiFetch<{ gabarits: CartoGabarit[]; arbre: CartoGabaritTree; revision: string | null }>(
      `/api/spaces/${spaceId}/branches/${branchId}/cartographie/types/${encodeURIComponent(slug)}/gabarits`,
      { method: 'PUT', body: JSON.stringify({ gabarits }) },
    ),
  // Contrôle des fiches sur la branche publiée et « Tout régénérer » dans le brouillon
  // (ticket 79eb7c44) : un type, ou tout l'espace (`typeSlug` absent).
  checkCartoFiches: (spaceId: string, branchId: string, typeSlug?: string) =>
    apiFetch<CartoFichesCheck>(
      `/api/spaces/${spaceId}/branches/${branchId}/cartographie/fiches/controle${
        typeSlug ? `?type=${encodeURIComponent(typeSlug)}` : ''
      }`,
    ),
  regenerateCartoFiches: (spaceId: string, branchId: string, typeSlug?: string) =>
    apiFetch<{ ecrites: string[]; supprimees: string[]; revision: string | null; types_refuses?: string[] }>(
      `/api/spaces/${spaceId}/branches/${branchId}/cartographie/fiches/regeneration`,
      { method: 'POST', body: JSON.stringify({ type: typeSlug ?? null }) },
    ),
  // L'aperçu de la fiche d'un objet : `reglage` absent, le gabarit enregistré `nom`.
  previewCartoFiche: (
    spaceId: string,
    branchId: string,
    slug: string,
    body: { objet: string; nom: string; reglage?: Omit<CartoGabarit, 'nom' | 'vus'> },
  ) =>
    apiFetch<{ fiche: string; tokens: number; chemin: string }>(
      `/api/spaces/${spaceId}/branches/${branchId}/cartographie/types/${encodeURIComponent(slug)}/gabarits/apercu`,
      { method: 'POST', body: JSON.stringify(body) },
    ),
  saveCartoPresentations: (spaceId: string, branchId: string, slug: string, presentations: CartoPresentation[]) =>
    apiFetch<{ presentations: CartoPresentation[]; revision: string | null }>(
      `/api/spaces/${spaceId}/branches/${branchId}/cartographie/types/${encodeURIComponent(slug)}/presentations`,
      { method: 'PUT', body: JSON.stringify({ presentations }) },
    ),
  saveCartoTypeLocks: (spaceId: string, branchId: string, slug: string, locks: CartoTypeLocks) =>
    apiFetch<{ verrous: CartoTypeLocks; revision: string | null }>(
      `/api/spaces/${spaceId}/branches/${branchId}/cartographie/types/${encodeURIComponent(slug)}/verrous`,
      { method: 'PUT', body: JSON.stringify(locks) },
    ),
  saveCartoAllowedLinks: (spaceId: string, branchId: string, slug: string, allowed: CartoAllowedLinks) =>
    apiFetch<{ liens_permis: CartoAllowedLinks; revision: string | null }>(
      `/api/spaces/${spaceId}/branches/${branchId}/cartographie/types/${encodeURIComponent(slug)}/liens-permis`,
      { method: 'PUT', body: JSON.stringify(allowed) },
    ),
  saveCartoTypeDefinition: (spaceId: string, branchId: string, slug: string, definition: string) =>
    apiFetch<{ definition: string; revision: string | null }>(
      `/api/spaces/${spaceId}/branches/${branchId}/cartographie/types/${encodeURIComponent(slug)}/definition`,
      { method: 'PUT', body: JSON.stringify({ definition }) },
    ),
  saveCartoTypeLabels: (spaceId: string, branchId: string, slug: string, labels: CartoTypeLabel[]) =>
    apiFetch<{ labels: CartoTypeLabel[]; revision: string | null }>(
      `/api/spaces/${spaceId}/branches/${branchId}/cartographie/types/${encodeURIComponent(slug)}/etiquettes`,
      { method: 'PUT', body: JSON.stringify({ labels }) },
    ),
  createCartoIcons: (spaceId: string, branchId: string) =>
    apiFetch<{ created: boolean; referentiel: string; revision: string | null }>(
      `/api/spaces/${spaceId}/branches/${branchId}/cartographie/icones`,
      { method: 'POST' },
    ),
  getCartoConstraintTargets: (spaceId: string, branchId: string, slug: string) =>
    apiFetch<CartoConstraintTargets>(
      `/api/spaces/${spaceId}/branches/${branchId}/cartographie/types/${encodeURIComponent(slug)}/contraintes/cibles`,
    ),
  // Ticket 18f04aa8 : retire du fichier du type les écarts `x-relations` caducs.
  repairCartoTypeRelations: (spaceId: string, branchId: string, slug: string) =>
    apiFetch<CartoTypeDetail & { fixed: CartoProblem[]; revision: string | null }>(
      `/api/spaces/${spaceId}/branches/${branchId}/cartographie/types/${encodeURIComponent(slug)}/relations/correction`,
      { method: 'POST' },
    ),
  deleteCartoType: (spaceId: string, branchId: string, slug: string) =>
    apiFetch<{ deleted: string; revision: string | null }>(
      `/api/spaces/${spaceId}/branches/${branchId}/cartographie/types/${encodeURIComponent(slug)}`,
      { method: 'DELETE' },
    ),
  // Liens du type vers des référentiels (ticket 43478978), dans son fichier d'extension.
  getCartoTypeLinks: (spaceId: string, branchId: string, slug: string) =>
    apiFetch<CartoTypeLinks>(
      `/api/spaces/${spaceId}/branches/${branchId}/cartographie/types/${encodeURIComponent(slug)}/referentiels`,
    ),
  saveCartoTypeLinks: (
    spaceId: string,
    branchId: string,
    slug: string,
    links: { referentiel: string; proprietes: Record<string, string> }[],
  ) =>
    apiFetch<CartoTypeLinks>(
      `/api/spaces/${spaceId}/branches/${branchId}/cartographie/types/${encodeURIComponent(slug)}/referentiels`,
      { method: 'PUT', body: JSON.stringify({ links }) },
    ),
  // Les valeurs proposées sur la fiche d'un objet, par lien.
  getCartoLinkChoices: (spaceId: string, branchId: string, slug: string) =>
    apiFetch<CartoLinkChoices>(
      `/api/spaces/${spaceId}/branches/${branchId}/cartographie/types/${encodeURIComponent(slug)}/referentiels/valeurs`,
    ),
  getCartoObjectColumns: (spaceId: string, branchId: string) =>
    apiFetch<CartoObjectColumns>(`/api/spaces/${spaceId}/branches/${branchId}/cartographie/objets-colonnes`),
  // Les objets trouvés dans leur texte intégral (documentation, propriétés « indexées »,
  // Gael 18/12/2026) : leurs références, que la liste ajoute à ce qu'elle trouve par nom.
  searchCartoObjectContent: (spaceId: string, branchId: string, q: string) =>
    apiFetch<{ refs: string[] }>(
      `/api/spaces/${spaceId}/branches/${branchId}/cartographie/objets/contenu?q=${encodeURIComponent(q)}`,
    ),
  listCartoObjects: (spaceId: string, branchId: string) =>
    apiFetch<{ readonly: boolean; objects: CartoObjectSummary[] }>(
      `/api/spaces/${spaceId}/branches/${branchId}/cartographie/objets`,
    ),
  // L'historique des valeurs d'un objet (ticket 173425d1) : `propriete` restreint aux
  // commits qui la touchent ; `curseur` : la page suivante.
  getCartoObjectHistory: (spaceId: string, branchId: string, ref: CartoRef, options: { propriete?: string; curseur?: number } = {}) => {
    const query = new URLSearchParams()
    if (options.propriete) query.set('propriete', options.propriete)
    if (options.curseur) query.set('curseur', String(options.curseur))
    const suffix = query.toString() ? `?${query.toString()}` : ''
    return apiFetch<CartoObjectHistory>(`/api/spaces/${spaceId}/branches/${branchId}/cartographie/objets/${cartoRefPath(ref)}/historique${suffix}`)
  },
  getCartoObject: (spaceId: string, branchId: string, ref: CartoRef) =>
    apiFetch<CartoObjectDetail>(`/api/spaces/${spaceId}/branches/${branchId}/cartographie/objets/${cartoRefPath(ref)}`),
  // « + Relier… » : types ArchiMate permis de `source` vers `target` (`type/CLÉ`), et types de
  // relation de l'espace qui reposent sur eux (ticket b58a0a13).
  /** Les types vers lesquels l'objet peut être relié (règle effective) : les cibles que
   * propose « + Relier… » et les types d'une cible créée à la volée (Gael, 01/12). */
  listRelationTargets: (spaceId: string, branchId: string, source: CartoRef) =>
    apiFetch<{ types: string[] }>(
      `/api/spaces/${spaceId}/branches/${branchId}/cartographie/objets/${cartoRefPath(source)}/cibles-permises`,
    ),
  listRelationTypes: (spaceId: string, branchId: string, source: CartoRef, target: CartoRef) =>
    // `verrouillees` : extrémités verrouillées (ticket fb3e6ee5), la création est grisée.
    apiFetch<{ archimate: string[]; types: CartoRelationTypeChoice[]; verrouillees?: CartoRef[] }>(
      `/api/spaces/${spaceId}/branches/${branchId}/cartographie/objets/${cartoRefPath(source)}/relations-permises?cible=${encodeURIComponent(target)}`,
    ),
  // Clé (unique dans son type) et type de l'espace : saisis à la création, figés ensuite.
  createCartoObject: (
    spaceId: string,
    branchId: string,
    body: CartoObjectBody & { key: string; type: string; source?: string; target?: string },
  ) =>
    apiFetch<CartoObjectDetail & { revision: string | null }>(
      `/api/spaces/${spaceId}/branches/${branchId}/cartographie/objets`,
      { method: 'POST', body: JSON.stringify(body) },
    ),
  saveCartoObject: (spaceId: string, branchId: string, ref: CartoRef, body: CartoObjectBody) =>
    apiFetch<CartoObjectDetail & { revision: string | null }>(
      `/api/spaces/${spaceId}/branches/${branchId}/cartographie/objets/${cartoRefPath(ref)}`,
      { method: 'PUT', body: JSON.stringify(body) },
    ),
  // Ticket 12892431 : la règle propre d'une relation et ce qui s'applique déjà.
  getCartoObjectRules: (spaceId: string, branchId: string, ref: CartoRef) =>
    apiFetch<CartoObjectRules>(`/api/spaces/${spaceId}/branches/${branchId}/cartographie/objets/${cartoRefPath(ref)}/calculs`),
  saveCartoObjectRules: (spaceId: string, branchId: string, ref: CartoRef, computed: CartoComputed[]) =>
    apiFetch<CartoObjectDetail & { revision: string | null }>(
      `/api/spaces/${spaceId}/branches/${branchId}/cartographie/objets/${cartoRefPath(ref)}/calculs`,
      { method: 'PUT', body: JSON.stringify({ computed }) },
    ),
  deleteCartoObject: (spaceId: string, branchId: string, ref: CartoRef) =>
    apiFetch<{ deleted: string; revision: string | null }>(
      `/api/spaces/${spaceId}/branches/${branchId}/cartographie/objets/${cartoRefPath(ref)}`,
      { method: 'DELETE' },
    ),
  // Ticket fb3e6ee5 : poser ou lever le verrou de fiche ; rend les verrous qui restent.
  setCartoObjectLock: (spaceId: string, branchId: string, ref: CartoRef, locked: boolean) =>
    apiFetch<{ locked: boolean; lock: CartoObjectLock; revision: string | null }>(
      `/api/spaces/${spaceId}/branches/${branchId}/cartographie/objets/${cartoRefPath(ref)}/verrou`,
      { method: 'PUT', body: JSON.stringify({ locked }) },
    ),
  // Ticket 77a27410 : tags gouvernés d'un objet (vocabulaire de la Gouvernance).
  getCartoObjectTags: (spaceId: string, branchId: string, ref: CartoRef) =>
    apiFetch<CartoObjectTags>(`/api/spaces/${spaceId}/branches/${branchId}/cartographie/objets/${cartoRefPath(ref)}/tags`),
  saveCartoObjectTags: (spaceId: string, branchId: string, ref: CartoRef, tags: string[]) =>
    apiFetch<CartoObjectTags & { revision: string | null }>(
      `/api/spaces/${spaceId}/branches/${branchId}/cartographie/objets/${cartoRefPath(ref)}/tags`,
      { method: 'PUT', body: JSON.stringify({ tags }) },
    ),
  // Tags gouvernés d'un diagramme, mêmes formes que ceux d'un objet ; enregistrés tout de
  // suite, hors du dessin : modèle ArchiMate et séquence (ticket ee5256c9), processus BPMN et
  // décision DMN (ticket 7658c23f). `kind` : le segment de la route du genre de diagramme.
  getCartoDiagramTags: (spaceId: string, branchId: string, kind: CartoTaggedKind, id: string) =>
    apiFetch<CartoObjectTags>(`/api/spaces/${spaceId}/branches/${branchId}/cartographie/${kind}/${encodeURIComponent(id)}/tags`),
  saveCartoDiagramTags: (spaceId: string, branchId: string, kind: CartoTaggedKind, id: string, tags: string[]) =>
    apiFetch<CartoObjectTags & { revision: string | null }>(
      `/api/spaces/${spaceId}/branches/${branchId}/cartographie/${kind}/${encodeURIComponent(id)}/tags`,
      { method: 'PUT', body: JSON.stringify({ tags }) },
    ),
  // Ticket 0318d40d : liens d'un objet vers un contrat, un dataset ou une page de
  // documentation, rangés hors de son fichier (permis sur un objet verrouillé).
  getCartoObjectLinks: (spaceId: string, branchId: string, ref: CartoRef) =>
    apiFetch<CartoObjectLinks>(`/api/spaces/${spaceId}/branches/${branchId}/cartographie/objets/${cartoRefPath(ref)}/liens`),
  saveCartoObjectLinks: (spaceId: string, branchId: string, ref: CartoRef, body: CartoObjectLinksBody) =>
    apiFetch<CartoObjectLinks & { revision: string | null }>(
      `/api/spaces/${spaceId}/branches/${branchId}/cartographie/objets/${cartoRefPath(ref)}/liens`,
      { method: 'PUT', body: JSON.stringify(body) },
    ),
  /** Les objets qui citent un dataset du domaine, chacun avec les datasets cités. */
  getCartoObjectsCitingDomain: (spaceId: string, branchId: string, domain: string) =>
    apiFetch<{ objects: (CartoCitingObject & { datasets: string[] })[] }>(
      `/api/spaces/${spaceId}/branches/${branchId}/cartographie/liens/citations/domaines/${encodeURIComponent(domain)}`,
    ),
  getCartoObjectsCitingDocument: (spaceId: string, branchId: string, id: string) =>
    apiFetch<{ objects: CartoCitingObject[] }>(
      `/api/spaces/${spaceId}/branches/${branchId}/cartographie/liens/citations/documents/${documentationIdPath(id)}`,
    ),
  /** Suppression en masse (ticket b37d0fbe) : ce qui peut partir part, en un seul
   * enregistrement ; le reste est rendu avec sa raison et ce qui le retient. */
  deleteCartoObjects: (spaceId: string, branchId: string, refs: CartoRef[]) =>
    apiFetch<CartoBulkDelete>(`/api/spaces/${spaceId}/branches/${branchId}/cartographie/objets/suppression`, {
      method: 'POST',
      body: JSON.stringify({ refs }),
    }),
  /** Les objets qu'une relation attache à chacun des objets donnés, désignés comme un
   * diagramme les garde (`type/CLÉ`, ou la clé seule) ; rien pour un objet introuvable. */
  cartoRelatedObjects: (spaceId: string, branchId: string, refs: string[]) =>
    apiFetch<{ related: Record<string, CartoRelatedObject[]> }>(
      `/api/spaces/${spaceId}/branches/${branchId}/cartographie/objets/relies`,
      { method: 'POST', body: JSON.stringify({ refs }) },
    ),
  listCartoModels: (spaceId: string, branchId: string) =>
    apiFetch<{ readonly: boolean; models: CartoModelSummary[]; rules: string[] }>(
      `/api/spaces/${spaceId}/branches/${branchId}/cartographie/modeles`,
    ),
  // Export d'un modèle (ticket db06b8e6) : formats proposés, puis le texte d'une vue.
  cartoModelExportFormats: (spaceId: string, branchId: string) =>
    apiFetch<DiagramExportFormats>(`/api/spaces/${spaceId}/branches/${branchId}/cartographie/modeles/export/formats`),
  exportCartoModel: (spaceId: string, branchId: string, slug: string, c: { format: string; genre: string; version: string; view: string }) =>
    apiFetch<DiagramExport>(
      `/api/spaces/${spaceId}/branches/${branchId}/cartographie/modeles/${encodeURIComponent(slug)}/export?${new URLSearchParams({
        format: c.format,
        genre: c.genre,
        version: c.version,
        vue: c.view,
      })}`,
    ),
  // Le voisinage d'un objet (fenêtre « Relations … de <objet> », ticket 3109d5f0) : un
  // modèle passager, jamais écrit, hydraté pour le composant ou exporté comme un modèle.
  hydrateCartoNeighbourhood: (spaceId: string, branchId: string, body: CartoNeighbourhood) =>
    apiFetch<Record<string, unknown>>(`/api/spaces/${spaceId}/branches/${branchId}/cartographie/voisinage/hydrate`, {
      method: 'POST',
      body: JSON.stringify(body),
    }),
  exportCartoNeighbourhood: (
    spaceId: string,
    branchId: string,
    body: CartoNeighbourhood & { format: string; genre: string; version: string },
  ) =>
    apiFetch<DiagramExport>(`/api/spaces/${spaceId}/branches/${branchId}/cartographie/voisinage/export`, {
      method: 'POST',
      body: JSON.stringify(body),
    }),
  // Export d'une séquence ou d'un processus (tickets d4cf683f, 9a7e6794) : même fenêtre
  // et même réponse que pour un modèle ; `kind` = `sequences` ou `processus`.
  cartoDiagramExportFormats: (spaceId: string, branchId: string, kind: 'sequences' | 'processus') =>
    apiFetch<DiagramExportFormats>(`/api/spaces/${spaceId}/branches/${branchId}/cartographie/${kind}/export/formats`),
  exportCartoDiagram: (
    spaceId: string,
    branchId: string,
    kind: 'sequences' | 'processus',
    key: string,
    c: { format: string; genre: string; version: string },
  ) =>
    apiFetch<DiagramExport>(
      `/api/spaces/${spaceId}/branches/${branchId}/cartographie/${kind}/${encodeURIComponent(key)}/export?${new URLSearchParams({
        format: c.format,
        genre: c.genre,
        version: c.version,
      })}`,
    ),
  getCartoModel: (spaceId: string, branchId: string, slug: string) =>
    apiFetch<CartoModelSummary & { problems: CartoProblem[] }>(
      `/api/spaces/${spaceId}/branches/${branchId}/cartographie/modeles/${encodeURIComponent(slug)}`,
    ),
  /** Le modèle hydraté que reçoit le composant (forme fixée par son contrat). */
  // `view` impose la vue lue, quel que soit le choix de l'écran : la version publiée pour
  // un cliché (ticket 713ea657), le brouillon pour le recalculer à la publication (417b9411).
  getCartoModelHydrated: (spaceId: string, branchId: string, slug: string, view?: SnapshotSource) =>
    apiFetch<Record<string, unknown>>(
      `/api/spaces/${spaceId}/branches/${branchId}/cartographie/modeles/${encodeURIComponent(slug)}/hydrate${view ? `?view=${view}` : ''}`,
    ),
  /** Les clichés d'un document et ce que l'écran du cadre doit savoir (ticket 713ea657). */
  listSnapshots: (spaceId: string, branchId: string, genre: SnapshotGenre, key: string) =>
    apiFetch<SnapshotList>(
      `${snapshotsPath(spaceId, branchId)}?genre=${encodeURIComponent(genre)}&cle=${encodeURIComponent(key)}`,
    ),
  /** Prend un cliché : l'image calculée dans le navigateur, son cadre et l'empreinte lue. */
  createSnapshot: (spaceId: string, branchId: string, body: SnapshotCreate) => {
    const form = new FormData()
    form.append('genre', body.genre)
    form.append('cle', body.key)
    if (body.view) form.append('vue', body.view)
    form.append('format', body.format)
    form.append('cadre', JSON.stringify(body.frame))
    form.append('empreinte', body.fingerprint)
    form.append('image', body.image, `cliche.${body.format}`)
    return apiUpload<SnapshotItem & { revision: string | null }>(snapshotsPath(spaceId, branchId), form, 'POST')
  },
  /** Recadre un cliché (ticket 9ad67d49) : nouveau cadre et vue, même GUID, même lien. */
  reframeSnapshot: (spaceId: string, branchId: string, id: string, body: SnapshotReframe) => {
    const form = new FormData()
    if (body.view) form.append('vue', body.view)
    form.append('cadre', JSON.stringify(body.frame))
    form.append('empreinte', body.fingerprint)
    form.append('image', body.image, `cliche.${body.format}`)
    return apiUpload<SnapshotItem>(`${snapshotsPath(spaceId, branchId)}/${encodeURIComponent(id)}`, form, 'PUT')
  },
  /** Supprime un cliché (ticket 9ad67d49) : son lien rend 404 aussitôt ; le pointeur quitte
   * le fichier d'extension par le brouillon. `genre` et `key` situent un pointeur perdu. */
  deleteSnapshot: (spaceId: string, branchId: string, id: string, genre: SnapshotGenre, key: string) =>
    apiFetch<{ id: string; deleted: boolean; revision: string | null }>(
      `${snapshotsPath(spaceId, branchId)}/${encodeURIComponent(id)}?genre=${encodeURIComponent(genre)}&cle=${encodeURIComponent(key)}`,
      { method: 'DELETE' },
    ),
  /** L'image d'un cliché vue avec un compte : l'image exposée, ou celle recalculée pour le
   * contenu `fingerprint` qui attend la fusion (ticket 417b9411). `version` (la date du
   * calcul) change l'adresse quand l'image change : un recadrage se voit aussitôt. */
  snapshotImageUrl: (spaceId: string, branchId: string, id: string, fingerprint?: string, version?: string) => {
    const params = new URLSearchParams()
    if (fingerprint) params.set('empreinte', fingerprint)
    if (version) params.set('v', version)
    const query = params.toString()
    return `${snapshotsPath(spaceId, branchId)}/${encodeURIComponent(id)}/image${query ? `?${query}` : ''}`
  },
  /** Les clichés que la publication du brouillon concerne (ticket 417b9411). */
  draftSnapshots: (spaceId: string, branchId: string) =>
    apiFetch<SnapshotSyncList>(`/api/spaces/${spaceId}/branches/${branchId}/draft/cliches`),
  /** Dépose l'image recalculée d'un cliché ; elle attend la fusion pour être servie. */
  resyncSnapshot: (spaceId: string, branchId: string, id: string, fingerprint: string, image: Blob, format: string) => {
    const form = new FormData()
    form.append('empreinte', fingerprint)
    form.append('image', image, `cliche.${format}`)
    return apiUpload<{ id: string; state: 'ok' | 'synced'; fingerprint: string }>(
      `/api/spaces/${spaceId}/branches/${branchId}/draft/cliches/${encodeURIComponent(id)}/resync`,
      form,
      'POST',
    )
  },
  /** La boîte à outils d'une vue ; les relations proposées sont celles entre les éléments
   * du modèle (`elements`), moins celles déjà posées dans la vue (`placed`), ticket da6d73de. */
  getCartoModelToolbox: (
    spaceId: string,
    branchId: string,
    slug: string,
    viewpoint: string,
    elements: CartoRef[] = [],
    placed: CartoRef[] = [],
  ) => {
    const query = new URLSearchParams({ point_de_vue: viewpoint })
    for (const e of elements) query.append('elements', e)
    for (const p of placed) query.append('posees', p)
    return apiFetch<{ groupes: CartoToolGroup[] }>(
      `/api/spaces/${spaceId}/branches/${branchId}/cartographie/modeles/${encodeURIComponent(slug)}/outils?${query.toString()}`,
    )
  },
  /** La fenêtre « Relier » (délégué `connect`, ticket b7e31e48) : relations existantes
   * entre les deux objets, et ce qu'il faut pour en créer une. Rien n'est écrit. */
  getCartoModelConnect: (spaceId: string, branchId: string, slug: string, source: CartoRef, target: CartoRef) =>
    apiFetch<CartoConnectChoices>(
      `/api/spaces/${spaceId}/branches/${branchId}/cartographie/modeles/${encodeURIComponent(slug)}/relier?source=${encodeURIComponent(source)}&cible=${encodeURIComponent(target)}`,
    ),
  /** Les types de relation d'un lien dessiné seulement, par le type de ses deux extrémités
   * (délégué `allowedGenericRelations`, ticket 4a43e2d2). Rien n'est écrit. */
  listCartoModelGenericLinks: (spaceId: string, branchId: string, slug: string, source: string, target: string) =>
    apiFetch<{ types: { type: string; archimate: string; libelle?: string; schema?: Record<string, unknown> }[] }>(
      `/api/spaces/${spaceId}/branches/${branchId}/cartographie/modeles/${encodeURIComponent(slug)}/liens-dessines?source=${encodeURIComponent(source)}&cible=${encodeURIComponent(target)}`,
    ),
  /** Les objets auxquels rattacher un élément générique (« Rattacher à un objet », ticket
   * 4a43e2d2) : ceux des types qui reposent sur son type ArchiMate, son type en tête. */
  listCartoModelAttachable: (spaceId: string, branchId: string, slug: string, archimate: string, type: string) =>
    apiFetch<{ objets: { cle: string; nom: string; type: string }[] } & CartoAttachAdmitted>(
      `/api/spaces/${spaceId}/branches/${branchId}/cartographie/modeles/${encodeURIComponent(slug)}/rattachables?archimate=${encodeURIComponent(archimate)}&type=${encodeURIComponent(type)}`,
    ),
  /** Le délégué de collage (ticket 5c7290d2) : un seul appel par collage, quel que soit le
   * nombre d'objets. Une lecture : rien n'est écrit. */
  pasteCartoModelObjects: (spaceId: string, branchId: string, slug: string, viewpoint: string, refs: CartoRef[]) =>
    apiFetch<CartoPasteAnswer>(
      `/api/spaces/${spaceId}/branches/${branchId}/cartographie/modeles/${encodeURIComponent(slug)}/coller`,
      { method: 'POST', body: JSON.stringify({ point_de_vue: viewpoint, objets: refs }) },
    ),
  dropCartoModelObject: (spaceId: string, branchId: string, slug: string, key: string) =>
    apiFetch<CartoDropResult>(
      `/api/spaces/${spaceId}/branches/${branchId}/cartographie/modeles/${encodeURIComponent(slug)}/pose/${cartoRefPath(key)}`,
    ),
  createCartoModel: (spaceId: string, branchId: string, body: CartoModelBody) =>
    apiFetch<CartoModelSummary & { revision: string | null }>(
      `/api/spaces/${spaceId}/branches/${branchId}/cartographie/modeles`,
      { method: 'POST', body: JSON.stringify(body) },
    ),
  /** Enregistre ce que rend `save()` du composant (modèle, graphique, nouvelles relations). */
  saveCartoModel: (
    spaceId: string,
    branchId: string,
    slug: string,
    body: {
      modele: Record<string, unknown>
      graphique: Record<string, unknown>
      nouvellesRelations: Record<string, unknown>[]
      /** Les objets modifiés dans l'inspecteur du diagramme (ticket 5468fbed). */
      objets?: { ref: string; name: string; documentation: string; properties: Record<string, unknown> }[]
      /** Retirer d'abord les éléments disparus de la cartographie (ticket c152f66b). */
      retirer_disparus?: boolean
      /** Les clés provisoires de `nouvellesRelations`, à remplacer par celle de la règle
       *  d'identifiant de leur type (ticket 51f4a51c). */
      cles_provisoires?: string[]
    },
  ) =>
    apiFetch<CartoModelSummary & { revision: string | null; created_relations: string[] }>(
      `/api/spaces/${spaceId}/branches/${branchId}/cartographie/modeles/${encodeURIComponent(slug)}`,
      { method: 'PUT', body: JSON.stringify(body) },
    ),
  deleteCartoModel: (spaceId: string, branchId: string, slug: string) =>
    apiFetch<{ deleted: string; revision: string | null }>(
      `/api/spaces/${spaceId}/branches/${branchId}/cartographie/modeles/${encodeURIComponent(slug)}`,
      { method: 'DELETE' },
    ),
  listCartoProcesses: (spaceId: string, branchId: string) =>
    apiFetch<{ readonly: boolean; processes: CartoProcessSummary[] }>(`/api/spaces/${spaceId}/branches/${branchId}/cartographie/processus`),
  getCartoProcess: (spaceId: string, branchId: string, key: string) =>
    apiFetch<CartoProcessSummary & { problems: CartoProblem[]; description: string }>(`/api/spaces/${spaceId}/branches/${branchId}/cartographie/processus/${encodeURIComponent(key)}`),
  /** Le fichier BPMN tel quel et les objets référencés (noms à jour), pour le composant.
   * `view` impose la vue lue pour un cliché (ticket 59ac0d8d), comme pour un modèle. */
  getCartoProcessContent: (spaceId: string, branchId: string, key: string, view?: SnapshotSource) =>
    apiFetch<{ key: string; content: string; references: { cle: string; nom: string; type: string }[] }>(
      `/api/spaces/${spaceId}/branches/${branchId}/cartographie/processus/${encodeURIComponent(key)}/contenu${view ? `?view=${view}` : ''}`,
    ),
  createCartoProcess: (spaceId: string, branchId: string, body: CartoProcessBody) =>
    apiFetch<CartoProcessSummary & { revision: string | null }>(`/api/spaces/${spaceId}/branches/${branchId}/cartographie/processus`, {
      method: 'POST',
      body: JSON.stringify(body),
    }),
  checkCartoProcessImport: (spaceId: string, branchId: string, body: { content: string; filename: string }) =>
    apiFetch<CartoProcessCheck>(`/api/spaces/${spaceId}/branches/${branchId}/cartographie/processus/verifier`, { method: 'POST', body: JSON.stringify(body) }),
  importCartoProcess: (spaceId: string, branchId: string, body: CartoProcessBody & { content: string }) =>
    apiFetch<CartoProcessSummary & { revision: string | null }>(`/api/spaces/${spaceId}/branches/${branchId}/cartographie/processus/importer`, {
      method: 'POST',
      body: JSON.stringify(body),
    }),
  attachCartoProcess: (spaceId: string, branchId: string, key: string, detailOf: string | null) =>
    apiFetch<CartoProcessSummary & { revision: string | null }>(`/api/spaces/${spaceId}/branches/${branchId}/cartographie/processus/${encodeURIComponent(key)}/rattacher`, {
      method: 'POST',
      body: JSON.stringify({ detail_of: detailOf }),
    }),
  /** Renomme un processus : son nom seul (et celui de son unique piscine de même nom). */
  renameCartoProcess: (spaceId: string, branchId: string, key: string, name: string) =>
    apiFetch<CartoProcessSummary & { revision: string | null }>(`/api/spaces/${spaceId}/branches/${branchId}/cartographie/processus/${encodeURIComponent(key)}/renommer`, {
      method: 'POST',
      body: JSON.stringify({ name }),
    }),
  deleteCartoProcess: (spaceId: string, branchId: string, key: string) =>
    apiFetch<{ deleted: string; revision: string | null }>(`/api/spaces/${spaceId}/branches/${branchId}/cartographie/processus/${encodeURIComponent(key)}`, {
      method: 'DELETE',
    }),
  listCartoDecisions: (spaceId: string, branchId: string) =>
    apiFetch<{ decisions: CartoDecisionSummary[] }>(`/api/spaces/${spaceId}/branches/${branchId}/cartographie/decisions`),
  /** Une décision : sa vignette, ses problèmes et le fichier tel qu'il est rangé. */
  getCartoDecision: (spaceId: string, branchId: string, key: string) =>
    apiFetch<CartoDecisionSummary & { problems: CartoProblem[]; content: string; description: string }>(
      `/api/spaces/${spaceId}/branches/${branchId}/cartographie/decisions/${encodeURIComponent(key)}`,
    ),
  createCartoDecision: (spaceId: string, branchId: string, body: CartoDecisionBody) =>
    apiFetch<CartoDecisionSummary & { revision: string | null }>(`/api/spaces/${spaceId}/branches/${branchId}/cartographie/decisions`, {
      method: 'POST',
      body: JSON.stringify(body),
    }),
  checkCartoDecisionImport: (spaceId: string, branchId: string, body: { content: string; filename: string }) =>
    apiFetch<CartoDecisionCheck>(`/api/spaces/${spaceId}/branches/${branchId}/cartographie/decisions/verifier`, {
      method: 'POST',
      body: JSON.stringify(body),
    }),
  importCartoDecision: (spaceId: string, branchId: string, body: CartoDecisionBody & { content: string }) =>
    apiFetch<CartoDecisionSummary & { revision: string | null }>(`/api/spaces/${spaceId}/branches/${branchId}/cartographie/decisions/importer`, {
      method: 'POST',
      body: JSON.stringify(body),
    }),
  /** Renomme une décision : le nom du `dmn:definitions` seul, la clé reste. */
  renameCartoDecision: (spaceId: string, branchId: string, key: string, name: string) =>
    apiFetch<CartoDecisionSummary & { revision: string | null }>(
      `/api/spaces/${spaceId}/branches/${branchId}/cartographie/decisions/${encodeURIComponent(key)}/renommer`,
      { method: 'POST', body: JSON.stringify({ name }) },
    ),
  attachCartoDecision: (spaceId: string, branchId: string, key: string, detailOf: string | null) =>
    apiFetch<CartoDecisionSummary & { revision: string | null }>(
      `/api/spaces/${spaceId}/branches/${branchId}/cartographie/decisions/${encodeURIComponent(key)}/rattacher`,
      { method: 'POST', body: JSON.stringify({ detail_of: detailOf }) },
    ),
  /** Le fichier DMN tel quel et les objets référencés (noms à jour), pour le composant. */
  // `view` impose la vue lue pour un cliché (ticket acbc47fe), comme pour un modèle.
  getCartoDecisionContent: (spaceId: string, branchId: string, key: string, view?: SnapshotSource) =>
    apiFetch<{ key: string; content: string; references: CartoDmnObject[]; styles?: Record<string, DmnShapeStyle> }>(
      `/api/spaces/${spaceId}/branches/${branchId}/cartographie/decisions/${encodeURIComponent(key)}/contenu${view ? `?view=${view}` : ''}`,
    ),
  /** L'écart entre participants réglé pour l'espace (feature 150a1bcb). */
  getSequenceSettings: (spaceId: string, branchId: string) =>
    apiFetch<SequenceSettingsAnswer>(`/api/spaces/${spaceId}/branches/${branchId}/cartographie/personnalisation/sequence`),
  saveSequenceSettings: (spaceId: string, branchId: string, participantGap: number | null) =>
    apiFetch<SequenceSettingsAnswer>(`/api/spaces/${spaceId}/branches/${branchId}/cartographie/personnalisation/sequence`, {
      method: 'PUT',
      body: JSON.stringify({ participant_gap: participantGap }),
    }),
  getDmnSettings: (spaceId: string, branchId: string) =>
    apiFetch<DmnSettingsAnswer>(`/api/spaces/${spaceId}/branches/${branchId}/cartographie/personnalisation/dmn`),
  saveDmnSettings: (spaceId: string, branchId: string, body: DmnSettings) =>
    apiFetch<DmnSettingsAnswer>(`/api/spaces/${spaceId}/branches/${branchId}/cartographie/personnalisation/dmn`, {
      method: 'PUT',
      body: JSON.stringify(body),
    }),
  getSequenceIcons: (spaceId: string, branchId: string) =>
    apiFetch<SequenceIconsAnswer>(`/api/spaces/${spaceId}/branches/${branchId}/cartographie/icones-sequences`),
  addSequenceIcon: (spaceId: string, branchId: string, name: string, svg: string) =>
    apiFetch<SequenceIconsAnswer>(`/api/spaces/${spaceId}/branches/${branchId}/cartographie/icones-sequences`, {
      method: 'POST',
      body: JSON.stringify({ name, svg }),
    }),
  replaceSequenceIcon: (spaceId: string, branchId: string, name: string, svg: string) =>
    apiFetch<SequenceIconsAnswer>(
      `/api/spaces/${spaceId}/branches/${branchId}/cartographie/icones-sequences/${encodeURIComponent(name)}`,
      { method: 'PUT', body: JSON.stringify({ svg }) },
    ),
  removeSequenceIcon: (spaceId: string, branchId: string, name: string) =>
    apiFetch<SequenceIconsAnswer>(
      `/api/spaces/${spaceId}/branches/${branchId}/cartographie/icones-sequences/${encodeURIComponent(name)}`,
      { method: 'DELETE' },
    ),
  getCartoDecisionToolbox: (spaceId: string, branchId: string, key: string) =>
    apiFetch<{ detail_of: string | null; groupes: CartoDmnToolGroup[] }>(
      `/api/spaces/${spaceId}/branches/${branchId}/cartographie/decisions/${encodeURIComponent(key)}/outils`,
    ),
  /** Les objets qu'un élément existant d'une décision peut désigner (rattachement après
   *  coup, ticket 1112c0c0) : même forme qu'un outil, triés par nom. */
  listCartoDecisionAttachable: (spaceId: string, branchId: string, key: string, element: string) =>
    apiFetch<{ element: string; objets: CartoDmnTool[] } & CartoAttachAdmitted>(
      `/api/spaces/${spaceId}/branches/${branchId}/cartographie/decisions/${encodeURIComponent(key)}/rattachables?element=${encodeURIComponent(element)}`,
    ),
  /** `description` (ticket 000d3a27) : absente, le XML rendu par le composant fait foi ; vide, elle est retirée. */
  saveCartoDecision: (spaceId: string, branchId: string, key: string, content: string, description?: string) =>
    apiFetch<CartoDecisionSummary & { revision: string | null }>(
      `/api/spaces/${spaceId}/branches/${branchId}/cartographie/decisions/${encodeURIComponent(key)}`,
      { method: 'PUT', body: JSON.stringify({ content, description }) },
    ),
  // --- Domaines de la cartographie (enabler c3d55735) ---
  listCartoDomains: (spaceId: string, branchId: string) =>
    apiFetch<CartoDomainList>(`/api/spaces/${spaceId}/branches/${branchId}/cartographie/domaines`),
  createCartoDomain: (spaceId: string, branchId: string, body: { slug: string; label: string; description: string }) =>
    apiFetch<CartoDomain & { revision: string | null }>(`/api/spaces/${spaceId}/branches/${branchId}/cartographie/domaines`, {
      method: 'POST',
      body: JSON.stringify(body),
    }),
  updateCartoDomain: (spaceId: string, branchId: string, slug: string, body: { label?: string; description?: string }) =>
    apiFetch<CartoDomain & { revision: string | null }>(
      `/api/spaces/${spaceId}/branches/${branchId}/cartographie/domaines/${encodeURIComponent(slug)}`,
      { method: 'PUT', body: JSON.stringify(body) },
    ),
  deleteCartoDomain: (spaceId: string, branchId: string, slug: string) =>
    apiFetch<void>(`/api/spaces/${spaceId}/branches/${branchId}/cartographie/domaines/${encodeURIComponent(slug)}`, {
      method: 'DELETE',
    }),
  /** Range l'élément dans `domain` et le retire des autres domaines ; null le sort de tout domaine. */
  placeInCartoDomain: (spaceId: string, branchId: string, type: CartoDomainMemberType, id: string, domain: string | null) =>
    apiFetch<CartoDomainList & { revision: string | null }>(
      `/api/spaces/${spaceId}/branches/${branchId}/cartographie/domaines/-/rattachement`,
      { method: 'PUT', body: JSON.stringify({ type, id, domain }) },
    ),
  // --- Séquences de la cartographie (epic « Cartographie — diagrammes de séquence ») ---
  listCartoSequences: (spaceId: string, branchId: string) =>
    apiFetch<{ sequences: CartoSequenceSummary[] }>(`/api/spaces/${spaceId}/branches/${branchId}/cartographie/sequences`),
  /** Une séquence : sa ligne de liste, ses problèmes, le Mermaid et l'annexe tels qu'ils sont rangés. */
  getCartoSequence: (spaceId: string, branchId: string, key: string) =>
    apiFetch<CartoSequenceDetail>(`/api/spaces/${spaceId}/branches/${branchId}/cartographie/sequences/${encodeURIComponent(key)}`),
  // `name` : le nom proposé (titre d'un diagramme de raw) ; sinon celui du fichier.
  checkCartoSequenceImport: (spaceId: string, branchId: string, body: { content: string; filename: string; name?: string }) =>
    apiFetch<CartoSequenceCheck>(`/api/spaces/${spaceId}/branches/${branchId}/cartographie/sequences/verifier`, {
      method: 'POST',
      body: JSON.stringify(body),
    }),
  // `origin` : le diagramme de raw importé (ticket 4ddec033), noté dans l'annexe.
  importCartoSequence: (spaceId: string, branchId: string, body: CartoSequenceBody & { content: string; origin?: CartoSequenceOrigin }) =>
    apiFetch<CartoSequenceSummary & { revision: string | null }>(`/api/spaces/${spaceId}/branches/${branchId}/cartographie/sequences/importer`, {
      method: 'POST',
      body: JSON.stringify(body),
    }),
  createCartoSequence: (spaceId: string, branchId: string, body: CartoSequenceBody) =>
    apiFetch<CartoSequenceSummary & { revision: string | null }>(`/api/spaces/${spaceId}/branches/${branchId}/cartographie/sequences`, {
      method: 'POST',
      body: JSON.stringify(body),
    }),
  /** Rattache la séquence à l'objet qu'elle détaille ; null la détache. */
  /** Renomme une séquence : le nom de son annexe seul, la clé et le Mermaid restent. */
  renameCartoSequence: (spaceId: string, branchId: string, key: string, name: string) =>
    apiFetch<CartoSequenceSummary & { revision: string | null }>(
      `/api/spaces/${spaceId}/branches/${branchId}/cartographie/sequences/${encodeURIComponent(key)}/renommer`,
      { method: 'POST', body: JSON.stringify({ name }) },
    ),
  attachCartoSequence: (spaceId: string, branchId: string, key: string, detailOf: string | null) =>
    apiFetch<CartoSequenceSummary & { revision: string | null }>(
      `/api/spaces/${spaceId}/branches/${branchId}/cartographie/sequences/${encodeURIComponent(key)}/rattacher`,
      { method: 'POST', body: JSON.stringify({ detail_of: detailOf }) },
    ),
  deleteCartoSequence: (spaceId: string, branchId: string, key: string) =>
    apiFetch<{ deleted: string; revision: string | null }>(
      `/api/spaces/${spaceId}/branches/${branchId}/cartographie/sequences/${encodeURIComponent(key)}`,
      { method: 'DELETE' },
    ),
  /** Le Mermaid, l'annexe et les objets cités (noms à jour), pour l'éditeur `urban-sequence`.
   * `view` impose la vue lue pour un cliché (ticket f67dbc4b), comme pour un modèle. */
  cartoSequenceContent: (spaceId: string, branchId: string, key: string, view?: SnapshotSource) =>
    apiFetch<CartoSequenceContent>(
      `/api/spaces/${spaceId}/branches/${branchId}/cartographie/sequences/${encodeURIComponent(key)}/contenu${view ? `?view=${view}` : ''}`,
    ),
  /** La boîte à outils de l'éditeur : les objets et les relations Flux de l'espace. */
  getCartoSequenceToolbox: (spaceId: string, branchId: string, key: string) =>
    apiFetch<CartoSequenceToolbox>(
      `/api/spaces/${spaceId}/branches/${branchId}/cartographie/sequences/${encodeURIComponent(key)}/outils`,
    ),
  /** Enregistre ce que rend l'éditeur (`getSource()` du composant) : le Mermaid et l'annexe.
   *  Le nom, la description et le rattachement absents de l'annexe envoyée sont repris de
   *  l'annexe actuelle ; `description` donnée la remplace (vide : retirée, ticket 000d3a27). */
  saveCartoSequence: (
    spaceId: string,
    branchId: string,
    key: string,
    body: { mermaid: string; extend: Record<string, unknown> | null; description?: string },
  ) =>
    apiFetch<CartoSequenceSummary & { revision: string | null }>(
      `/api/spaces/${spaceId}/branches/${branchId}/cartographie/sequences/${encodeURIComponent(key)}`,
      { method: 'PUT', body: JSON.stringify(body) },
    ),
  // Toutes les sources en un appel (ticket 5f34499f).
  listCollectedContracts: (spaceId: string, branchId: string) =>
    apiFetch<{ contracts: CollectedContract[]; exposures_visible: boolean }>(
      `/api/spaces/${spaceId}/branches/${branchId}/raw-explorer/contracts`,
    ),
  // --- Espace Contrats -------------------------------------------------------
  listContratExposures: (spaceId: string, branchId: string, source: string) =>
    apiFetch<{ exposures: ContratExposure[] }>(
      `/api/spaces/${spaceId}/branches/${branchId}/contrats/expositions?source=${encodeURIComponent(source)}`,
    ),
  suggestExposedVersionName: (
    spaceId: string,
    branchId: string,
    key: string,
    source: string,
    path: string,
    view = '',
  ) =>
    apiFetch<{ name: string; format: ContratFormat; views?: ContractView[] }>(
      `/api/spaces/${spaceId}/branches/${branchId}/contrats/exposer/nom-propose?${new URLSearchParams({ key, source, path, view })}`,
    ),
  // Nom et clé de la règle de nommage de la source, et le contrat du même format qui porte
  // cette clé (ticket 1ffc4aab). `by_rule` faux : pas de règle, la fenêtre garde sa proposition.
  proposeExposureNaming: (spaceId: string, branchId: string, source: string, path: string) =>
    apiFetch<ExposureNaming>(
      `/api/spaces/${spaceId}/branches/${branchId}/contrats/exposer/proposition?${new URLSearchParams({ source, path })}`,
    ),
  // Vues des contrats (ticket 9cfc2116) : la section des Réglages, réservée aux administrateurs.
  listContractViews: (spaceId: string, branchId: string) =>
    apiFetch<{ views: ContractViewEntry[]; state: string | null }>(
      `/api/spaces/${spaceId}/branches/${branchId}/contrats-vues`,
    ),
  createContractView: (spaceId: string, branchId: string, format: ContratFormat, label: string) =>
    apiFetch<{ views: ContractViewEntry[]; state: string | null }>(
      `/api/spaces/${spaceId}/branches/${branchId}/contrats-vues`,
      { method: 'POST', body: JSON.stringify({ format, label }) },
    ),
  renameContractView: (spaceId: string, branchId: string, format: ContratFormat, key: string, label: string) =>
    apiFetch<{ views: ContractViewEntry[]; state: string | null }>(
      `/api/spaces/${spaceId}/branches/${branchId}/contrats-vues/${encodeURIComponent(format)}/${encodeURIComponent(key)}`,
      { method: 'PATCH', body: JSON.stringify({ label }) },
    ),
  removeContractView: (spaceId: string, branchId: string, format: ContratFormat, key: string) =>
    apiFetch<{ views: ContractViewEntry[]; state: string | null }>(
      `/api/spaces/${spaceId}/branches/${branchId}/contrats-vues/${encodeURIComponent(format)}/${encodeURIComponent(key)}`,
      { method: 'DELETE' },
    ),
  /** Change la vue d'une version (`name` : sa référence), ou la retire (`view` vide). */
  setContratVersionView: (spaceId: string, branchId: string, key: string, name: string, view: string) =>
    apiFetch<ContratDetail>(
      `/api/spaces/${spaceId}/branches/${branchId}/contrats/${encodeURIComponent(key)}/versions/${encodeURIComponent(name)}/vue`,
      { method: 'PUT', body: JSON.stringify({ view }) },
    ),
  exposeContratVersion: (
    spaceId: string,
    branchId: string,
    body: {
      key: string
      name: string
      create: boolean
      version: string
      source: string
      path: string
      /** Domaine du contrat créé du même coup (`create`), obligatoire alors. */
      domain?: string
      /** La vue de la version (ticket 9cfc2116) ; absente ou vide : aucune. */
      view?: string
      /** Propriétaire du contrat créé (`create`) ; absent : celui de la source ; vide : aucun. */
      owner?: string
    },
  ) =>
    apiFetch<ContratDetail>(`/api/spaces/${spaceId}/branches/${branchId}/contrats/exposer`, {
      method: 'POST',
      body: JSON.stringify(body),
    }),
  listContrats: (spaceId: string, branchId: string) =>
    apiFetch<{
      contracts: ContratSummary[]
      problems: ContratProblem[]
      formats: ContratFormat[]
      /** Les domaines (Gael, 07/12/2026) : décrits par un fichier ou utilisés par un contrat. */
      domains: ContratDomain[]
    }>(`/api/spaces/${spaceId}/branches/${branchId}/contrats`),
  /** Comparer les méthodes de contrats cochés avant de les associer (ticket e4e7018f). */
  compareContrats: (spaceId: string, branchId: string, keys: string[], reference: string, method = '') => {
    const query = new URLSearchParams()
    for (const key of keys) query.append('cles', key)
    if (reference) query.set('reference', reference)
    if (method) query.set('methode', method)
    return apiFetch<ContratComparison>(`/api/spaces/${spaceId}/branches/${branchId}/contrats/comparer?${query}`)
  },
  planContratAssociation: (spaceId: string, branchId: string, body: ContratAssociateBody) =>
    apiFetch<ContratAssociationPlan>(`/api/spaces/${spaceId}/branches/${branchId}/contrats/associer/plan`, {
      method: 'POST',
      body: JSON.stringify(body),
    }),
  associateContrats: (spaceId: string, branchId: string, body: ContratAssociateBody) =>
    apiFetch<{ kept: string; deleted: string[]; links: string[]; revision: string | null }>(
      `/api/spaces/${spaceId}/branches/${branchId}/contrats/associer`,
      { method: 'POST', body: JSON.stringify(body) },
    ),
  // Les doublons présumés, en lignes d'association (Gael, 18/12/2026).
  // `domain` : seulement ce domaine (la page d'un domaine) ; absent : tous.
  contratDuplicates: (spaceId: string, branchId: string, domain?: string) =>
    apiFetch<ContratDuplicates>(
      `/api/spaces/${spaceId}/branches/${branchId}/contrats/associer/doublons${domain ? `?domaine=${encodeURIComponent(domain)}` : ''}`,
    ),
  contratAssociationDifference: (spaceId: string, branchId: string, step: ContratAssociateStep) => {
    const query = new URLSearchParams({
      genre: step.kind,
      contrat: step.contract,
      element: step.item,
      contre: step.against,
      cible: step.target,
    })
    return apiFetch<{ path: string; current: string | null; incoming: string | null }>(
      `/api/spaces/${spaceId}/branches/${branchId}/contrats/associer/difference?${query}`,
    )
  },
  createContrat: (
    spaceId: string,
    branchId: string,
    body: { key: string; name: string; format: string; domain: string },
  ) =>
    apiFetch<ContratDetail>(`/api/spaces/${spaceId}/branches/${branchId}/contrats`, {
      method: 'POST',
      body: JSON.stringify(body),
    }),
  getContrat: (spaceId: string, branchId: string, key: string) =>
    apiFetch<ContratDetail>(`/api/spaces/${spaceId}/branches/${branchId}/contrats/${encodeURIComponent(key)}`),
  saveContratTags: (spaceId: string, branchId: string, key: string, tags: string[]) =>
    apiFetch<ContratDetail>(`/api/spaces/${spaceId}/branches/${branchId}/contrats/${encodeURIComponent(key)}/tags`, {
      method: 'PUT',
      body: JSON.stringify({ tags }),
    }),
  saveContratOwner: (spaceId: string, branchId: string, key: string, owner: string | null) =>
    apiFetch<ContratDetail>(`/api/spaces/${spaceId}/branches/${branchId}/contrats/${encodeURIComponent(key)}/proprietaire`, {
      method: 'PUT',
      body: JSON.stringify({ owner }),
    }),
  saveContratDescription: (spaceId: string, branchId: string, key: string, description: string) =>
    apiFetch<ContratDetail>(`/api/spaces/${spaceId}/branches/${branchId}/contrats/${encodeURIComponent(key)}/description`, {
      method: 'PUT',
      body: JSON.stringify({ description }),
    }),
  getContratInheritedTags: (spaceId: string, branchId: string, key: string) =>
    apiFetch<{ tags: ContratInheritedTag[] }>(
      `/api/spaces/${spaceId}/branches/${branchId}/contrats/${encodeURIComponent(key)}/tags-herites`,
    ),
  /** Crée un domaine vide (Gael, 07/12/2026 : « + Nouveau domaine ») ; le domaine est le slug du libellé. */
  createContratDomain: (spaceId: string, branchId: string, label: string) =>
    apiFetch<{ domain: ContratDomain }>(`/api/spaces/${spaceId}/branches/${branchId}/contrats/domaines`, {
      method: 'POST',
      body: JSON.stringify({ label }),
    }),
  /** Remplace les liens d'un domaine (07/12/2026) : toute la liste, dans l'ordre. */
  saveContratDomainLinks: (spaceId: string, branchId: string, slug: string, links: ContratDomainLink[]) =>
    apiFetch<{ domain: ContratDomain }>(
      `/api/spaces/${spaceId}/branches/${branchId}/contrats/domaines/${encodeURIComponent(slug)}/liens`,
      { method: 'PUT', body: JSON.stringify({ links }) },
    ),
  /** Les contrats dont l'objet `ref` (« type/CLÉ ») est le propriétaire (15/12/2026). */
  listContratsOwnedBy: (spaceId: string, branchId: string, ref: string) =>
    apiFetch<{ contracts: ContratOwned[] }>(
      `/api/spaces/${spaceId}/branches/${branchId}/contrats/proprietaire?ref=${encodeURIComponent(ref)}`,
    ),
  /** Les contrats qui ont une version exposée depuis la source, et la case proposée quand son
   * propriétaire quitte `previous` (ticket a7e882d1). */
  listSourceOwnedContracts: (spaceId: string, branchId: string, source: string, previous: string) =>
    apiFetch<{ contracts: SourceOwnedContract[] }>(
      `/api/spaces/${spaceId}/branches/${branchId}/contrats/source-proprietaire?source=${encodeURIComponent(source)}&previous=${encodeURIComponent(previous)}`,
    ),
  /** Pose le propriétaire de la source (vide : retiré) sur les contrats `keys`, contrat par
   * contrat : un refus est rendu pour ce contrat seul (ticket a7e882d1). */
  saveSourceOwnedContracts: (spaceId: string, branchId: string, source: string, owner: string, keys: string[]) =>
    apiFetch<{ contracts: SourceOwnedContractResult[]; revision: string | null }>(
      `/api/spaces/${spaceId}/branches/${branchId}/contrats/source-proprietaire`,
      { method: 'PUT', body: JSON.stringify({ source, owner, keys }) },
    ),
  /** Supprime un domaine vide (15/12/2026) et ses liens ; refusé tant qu'un contrat y est rangé. */
  deleteContratDomain: (spaceId: string, branchId: string, slug: string) =>
    apiFetch<void>(`/api/spaces/${spaceId}/branches/${branchId}/contrats/domaines/${encodeURIComponent(slug)}`, {
      method: 'DELETE',
    }),
  /** Range le contrat dans un autre domaine (07/12/2026) : ses fichiers sont renommés. */
  moveContrat: (spaceId: string, branchId: string, key: string, domain: string) =>
    apiFetch<ContratDetail>(`/api/spaces/${spaceId}/branches/${branchId}/contrats/${encodeURIComponent(key)}/domaine`, {
      method: 'PUT',
      body: JSON.stringify({ domain }),
    }),
  renameContrat: (spaceId: string, branchId: string, key: string, name: string) =>
    apiFetch<ContratDetail>(`/api/spaces/${spaceId}/branches/${branchId}/contrats/${encodeURIComponent(key)}`, {
      method: 'PATCH',
      body: JSON.stringify({ name }),
    }),
  deleteContrat: (spaceId: string, branchId: string, key: string) =>
    apiFetch<void>(`/api/spaces/${spaceId}/branches/${branchId}/contrats/${encodeURIComponent(key)}`, {
      method: 'DELETE',
    }),
  analyzeContratVersion: (
    spaceId: string,
    branchId: string,
    key: string,
    body: { filename: string; content: string },
  ) =>
    apiFetch<ContratVersionAnalysis>(
      `/api/spaces/${spaceId}/branches/${branchId}/contrats/${encodeURIComponent(key)}/versions/analyser`,
      { method: 'POST', body: JSON.stringify(body) },
    ),
  depositContratVersion: (
    spaceId: string,
    branchId: string,
    key: string,
    name: string,
    /** `url` : fichier récupéré après « Ouvrir » sur un contrat protégé (ticket 88b24cc4). */
    body: { filename: string; content: string; replace: boolean; url?: string },
  ) =>
    apiFetch<ContratDetail>(
      `/api/spaces/${spaceId}/branches/${branchId}/contrats/${encodeURIComponent(key)}/versions/${encodeURIComponent(name)}`,
      { method: 'PUT', body: JSON.stringify(body) },
    ),
  // Version par URL (ticket 88b24cc4) : lue par le serveur.
  analyzeContratUrl: (spaceId: string, branchId: string, key: string, url: string) =>
    apiFetch<ContratUrlAnalysis>(
      `/api/spaces/${spaceId}/branches/${branchId}/contrats/${encodeURIComponent(key)}/versions/url/analyser`,
      { method: 'POST', body: JSON.stringify({ url }) },
    ),
  addContratUrlVersion: (spaceId: string, branchId: string, key: string, name: string, url: string, replace: boolean) =>
    apiFetch<ContratDetail>(
      `/api/spaces/${spaceId}/branches/${branchId}/contrats/${encodeURIComponent(key)}/versions/${encodeURIComponent(name)}/url`,
      { method: 'PUT', body: JSON.stringify({ url, replace }) },
    ),
  refreshContratVersion: (spaceId: string, branchId: string, key: string, name: string) =>
    apiFetch<ContratDetail & { changed: boolean }>(
      `/api/spaces/${spaceId}/branches/${branchId}/contrats/${encodeURIComponent(key)}/versions/${encodeURIComponent(name)}/rafraichir`,
      { method: 'POST' },
    ),
  contratUrlState: (spaceId: string, branchId: string, key: string, name: string) =>
    apiFetch<ContratUrlState>(
      `/api/spaces/${spaceId}/branches/${branchId}/contrats/${encodeURIComponent(key)}/versions/${encodeURIComponent(name)}/etat-url`,
    ),
  // Schémas complémentaires d'une opération (tickets 937bfcea, 91d29a37).
  addContratSchema: (
    spaceId: string,
    branchId: string,
    key: string,
    body: { key: string; name: string; operation: string; format: string; recognition: string },
  ) =>
    apiFetch<ContratDetail>(`/api/spaces/${spaceId}/branches/${branchId}/contrats/${encodeURIComponent(key)}/schemas`, {
      method: 'POST',
      body: JSON.stringify(body),
    }),
  removeContratSchema: (spaceId: string, branchId: string, key: string, schema: string) =>
    apiFetch<ContratDetail>(
      `/api/spaces/${spaceId}/branches/${branchId}/contrats/${encodeURIComponent(key)}/schemas/${encodeURIComponent(schema)}`,
      { method: 'DELETE' },
    ),
  depositContratSchemaVersion: (
    spaceId: string,
    branchId: string,
    key: string,
    schema: string,
    name: string,
    body: { filename: string; content: string; replace: boolean; url?: string },
  ) =>
    apiFetch<ContratDetail>(
      `/api/spaces/${spaceId}/branches/${branchId}/contrats/${encodeURIComponent(key)}/schemas/${encodeURIComponent(schema)}/versions/${encodeURIComponent(name)}`,
      { method: 'PUT', body: JSON.stringify(body) },
    ),
  addContratSchemaUrlVersion: (
    spaceId: string,
    branchId: string,
    key: string,
    schema: string,
    name: string,
    url: string,
    replace: boolean,
  ) =>
    apiFetch<ContratDetail>(
      `/api/spaces/${spaceId}/branches/${branchId}/contrats/${encodeURIComponent(key)}/schemas/${encodeURIComponent(schema)}/versions/${encodeURIComponent(name)}/url`,
      { method: 'PUT', body: JSON.stringify({ url, replace }) },
    ),
  removeContratSchemaVersion: (spaceId: string, branchId: string, key: string, schema: string, name: string) =>
    apiFetch<ContratDetail>(
      `/api/spaces/${spaceId}/branches/${branchId}/contrats/${encodeURIComponent(key)}/schemas/${encodeURIComponent(schema)}/versions/${encodeURIComponent(name)}`,
      { method: 'DELETE' },
    ),
  getContratSchemaVersion: (spaceId: string, branchId: string, key: string, schema: string, name: string) =>
    apiFetch<ContratSchemaVersionContent>(
      `/api/spaces/${spaceId}/branches/${branchId}/contrats/${encodeURIComponent(key)}/schemas/${encodeURIComponent(schema)}/versions/${encodeURIComponent(name)}`,
    ),
  contratSchemaVersionDownloadUrl: (spaceId: string, branchId: string, key: string, schema: string, name: string) =>
    `/api/spaces/${spaceId}/branches/${branchId}/contrats/${encodeURIComponent(key)}/schemas/${encodeURIComponent(schema)}/versions/${encodeURIComponent(name)}/telecharger`,
  // « Migrer dans l'espace Contrats » (ticket 8557af9d).
  migrateContratVersion: (spaceId: string, branchId: string, key: string, name: string) =>
    apiFetch<ContratDetail>(
      `/api/spaces/${spaceId}/branches/${branchId}/contrats/${encodeURIComponent(key)}/versions/${encodeURIComponent(name)}/migrate`,
      { method: 'POST' },
    ),
  migrateContratDocument: (spaceId: string, branchId: string, key: string, documentKey: string) =>
    apiFetch<ContratDetail>(
      `/api/spaces/${spaceId}/branches/${branchId}/contrats/${encodeURIComponent(key)}/documents/${encodeURIComponent(documentKey)}/migrate`,
      { method: 'POST' },
    ),
  // Contrat de fichiers (ticket c568a195) : le contenu d'une version, écrit élément par élément.
  getContratSpecification: (spaceId: string, branchId: string, key: string, version: string) =>
    apiFetch<ContratSpecification>(
      `${contratPath(spaceId, branchId, key)}/versions/${encodeURIComponent(version)}/specification`,
    ),
  createContratFilesVersion: (spaceId: string, branchId: string, key: string, name: string) =>
    apiFetch<ContratSpecificationWrite>(`${contratPath(spaceId, branchId, key)}/versions`, {
      method: 'POST',
      body: JSON.stringify({ name }),
    }),
  /** Pose la note de la dernière version (ticket 7a284a06) ; une ancienne version est figée. */
  setContratFilesVersionNote: (spaceId: string, branchId: string, key: string, version: string, note: string) =>
    apiFetch<ContratSpecificationWrite>(`${specPath(spaceId, branchId, key, version)}/note`, {
      method: 'PUT',
      body: JSON.stringify({ note }),
    }),
  putContratFilesParty: (
    spaceId: string,
    branchId: string,
    key: string,
    version: string,
    partyKey: string,
    body: { name: string; create: boolean },
  ) =>
    apiFetch<ContratSpecificationWrite>(`${specPath(spaceId, branchId, key, version)}/parties/${encodeURIComponent(partyKey)}`, {
      method: 'PUT',
      body: JSON.stringify(body),
    }),
  dropContratFilesParty: (spaceId: string, branchId: string, key: string, version: string, partyKey: string) =>
    apiFetch<ContratSpecificationWrite>(`${specPath(spaceId, branchId, key, version)}/parties/${encodeURIComponent(partyKey)}`, {
      method: 'DELETE',
    }),
  putContratFilesFile: (spaceId: string, branchId: string, key: string, version: string, fileKey: string, body: ContratFilesFileBody) =>
    apiFetch<ContratSpecificationWrite>(`${specPath(spaceId, branchId, key, version)}/fichiers/${encodeURIComponent(fileKey)}`, {
      method: 'PUT',
      body: JSON.stringify(body),
    }),
  dropContratFilesFile: (spaceId: string, branchId: string, key: string, version: string, fileKey: string) =>
    apiFetch<ContratSpecificationWrite>(`${specPath(spaceId, branchId, key, version)}/fichiers/${encodeURIComponent(fileKey)}`, {
      method: 'DELETE',
    }),
  /** Ajoute une colonne (`previous` vide, à la fin ou au rang `position`) ou modifie la colonne `previous`. */
  putContratFilesColumn: (
    spaceId: string,
    branchId: string,
    key: string,
    version: string,
    fileKey: string,
    body: { column: ContratFilesColumn; previous: string; position?: number; metadata?: ContratColumnMetadata[] },
  ) =>
    apiFetch<ContratSpecificationWrite>(`${specPath(spaceId, branchId, key, version)}/fichiers/${encodeURIComponent(fileKey)}/colonnes`, {
      method: 'PUT',
      body: JSON.stringify(body),
    }),
  /** Ce qu'une référence posée sur une colonne peut viser (ticket f48544d8). */
  getContratReferenceChoices: (spaceId: string, branchId: string) =>
    apiFetch<ContratReferenceChoices>(`/api/spaces/${spaceId}/branches/${branchId}/contrats/-/cibles-de-reference`),
  /** Les colonnes de contrats qui référencent une cible (ticket 682eb892) : `ref` sa désignation, ou
   *  `domain` pour tous les datasets d'un domaine. */
  getContratReferencingColumns: (spaceId: string, branchId: string, kind: string, target: { ref?: string; domain?: string }) =>
    apiFetch<{ columns: ContratReferencingColumn[] }>(
      `/api/spaces/${spaceId}/branches/${branchId}/contrats/-/colonnes-referencantes?${new URLSearchParams({
        cible: kind,
        ...(target.ref ? { ref: target.ref } : {}),
        ...(target.domain ? { domaine: target.domain } : {}),
      }).toString()}`,
    ),
  /** Ajoute plusieurs colonnes à la fin du fichier, en une écriture : toutes ou aucune (coller depuis un tableur). */
  addContratFilesColumns: (
    spaceId: string,
    branchId: string,
    key: string,
    version: string,
    fileKey: string,
    columns: ContratFilesColumn[],
    /** Importer depuis un schéma : les listes nouvelles que ces colonnes citent, créées dans
     * la même écriture. */
    lists: ContratFilesValueList[] = [],
  ) =>
    apiFetch<ContratSpecificationWrite>(
      `${specPath(spaceId, branchId, key, version)}/fichiers/${encodeURIComponent(fileKey)}/colonnes/ajouter`,
      { method: 'POST', body: JSON.stringify(lists.length > 0 ? { columns, lists } : { columns }) },
    ),
  /** Choisit la colonne qui commande d'un fichier (vide : aucune) ; en changer supprime les règles. */
  setContratFilesControl: (spaceId: string, branchId: string, key: string, version: string, fileKey: string, column: string) =>
    apiFetch<ContratSpecificationWrite>(`${specPath(spaceId, branchId, key, version)}/fichiers/${encodeURIComponent(fileKey)}/commande`, {
      method: 'PUT',
      body: JSON.stringify({ column }),
    }),
  /** Règle une valeur de la colonne qui commande : partie émettrice, description, cases (remplacées en entier). */
  putContratFilesRule: (spaceId: string, branchId: string, key: string, version: string, fileKey: string, rule: ContratFilesRule) =>
    apiFetch<ContratSpecificationWrite>(`${specPath(spaceId, branchId, key, version)}/fichiers/${encodeURIComponent(fileKey)}/regles`, {
      method: 'PUT',
      body: JSON.stringify(rule),
    }),
  /** Efface les règles d'une valeur : elle revient aux obligations par défaut. */
  dropContratFilesRule: (spaceId: string, branchId: string, key: string, version: string, fileKey: string, value: string) =>
    apiFetch<ContratSpecificationWrite>(
      `${specPath(spaceId, branchId, key, version)}/fichiers/${encodeURIComponent(fileKey)}/regles?valeur=${encodeURIComponent(value)}`,
      { method: 'DELETE' },
    ),
  /** Copie les cases d'une valeur vers d'autres, en une écriture. */
  copyContratFilesRule: (spaceId: string, branchId: string, key: string, version: string, fileKey: string, source: string, targets: string[]) =>
    apiFetch<ContratSpecificationWrite>(
      `${specPath(spaceId, branchId, key, version)}/fichiers/${encodeURIComponent(fileKey)}/regles/copier`,
      { method: 'POST', body: JSON.stringify({ source, targets }) },
    ),
  moveContratFilesColumn: (
    spaceId: string,
    branchId: string,
    key: string,
    version: string,
    fileKey: string,
    column: string,
    position: number,
  ) =>
    apiFetch<ContratSpecificationWrite>(
      `${specPath(spaceId, branchId, key, version)}/fichiers/${encodeURIComponent(fileKey)}/colonnes/deplacer`,
      { method: 'POST', body: JSON.stringify({ column, position }) },
    ),
  dropContratFilesColumn: (spaceId: string, branchId: string, key: string, version: string, fileKey: string, column: string) =>
    apiFetch<ContratSpecificationWrite>(
      `${specPath(spaceId, branchId, key, version)}/fichiers/${encodeURIComponent(fileKey)}/colonnes?colonne=${encodeURIComponent(column)}`,
      { method: 'DELETE' },
    ),
  putContratFilesList: (spaceId: string, branchId: string, key: string, version: string, listKey: string, body: ContratFilesListBody) =>
    apiFetch<ContratSpecificationWrite>(`${specPath(spaceId, branchId, key, version)}/listes/${encodeURIComponent(listKey)}`, {
      method: 'PUT',
      body: JSON.stringify(body),
    }),
  dropContratFilesList: (spaceId: string, branchId: string, key: string, version: string, listKey: string) =>
    apiFetch<ContratSpecificationWrite>(`${specPath(spaceId, branchId, key, version)}/listes/${encodeURIComponent(listKey)}`, {
      method: 'DELETE',
    }),
  // Contrat de messages (MOM, ticket 49e90b62).
  getContratMessages: (spaceId: string, branchId: string, key: string, version: string) =>
    apiFetch<ContratMessagesContent>(messagesPath(spaceId, branchId, key, version)),
  /** Nouvelle version : copie de la dernière ; la première part vide, avec sa technologie. */
  createContratMessagesVersion: (spaceId: string, branchId: string, key: string, name: string, technology = '') =>
    apiFetch<ContratMessagesWrite>(`${contratPath(spaceId, branchId, key)}/messages/versions`, {
      method: 'POST',
      body: JSON.stringify({ name, technology }),
    }),
  setContratMessagesVersionNote: (spaceId: string, branchId: string, key: string, version: string, note: string) =>
    apiFetch<ContratMessagesWrite>(`${messagesPath(spaceId, branchId, key, version)}/note`, {
      method: 'PUT',
      body: JSON.stringify({ note }),
    }),
  setContratMessagesTechnology: (spaceId: string, branchId: string, key: string, version: string, technology: string) =>
    apiFetch<ContratMessagesWrite>(`${messagesPath(spaceId, branchId, key, version)}/technologie`, {
      method: 'PUT',
      body: JSON.stringify({ technology }),
    }),
  /** Ajoute un canal (`previous` vide) ou modifie le canal `previous` ; ses messages sont gardés. */
  putContratMessagesChannel: (spaceId: string, branchId: string, key: string, version: string, channel: ContratMessagesChannelBody, previous = '') =>
    apiFetch<ContratMessagesWrite>(`${messagesPath(spaceId, branchId, key, version)}/canaux`, {
      method: 'PUT',
      body: JSON.stringify({ channel, previous }),
    }),
  deleteContratMessagesChannel: (spaceId: string, branchId: string, key: string, version: string, channel: string) =>
    apiFetch<ContratMessagesWrite>(`${messagesPath(spaceId, branchId, key, version)}/canaux?${new URLSearchParams({ channel })}`, {
      method: 'DELETE',
    }),
  putContratMessagesMessage: (
    spaceId: string,
    branchId: string,
    key: string,
    version: string,
    channel: string,
    message: ContratMessagesMessageBody,
    previous = '',
  ) =>
    apiFetch<ContratMessagesWrite>(`${messagesPath(spaceId, branchId, key, version)}/canaux/messages`, {
      method: 'PUT',
      body: JSON.stringify({ channel, message, previous }),
    }),
  deleteContratMessagesMessage: (spaceId: string, branchId: string, key: string, version: string, channel: string, message: string) =>
    apiFetch<ContratMessagesWrite>(`${messagesPath(spaceId, branchId, key, version)}/canaux/messages?${new URLSearchParams({ channel, message })}`, {
      method: 'DELETE',
    }),
  removeContratVersion: (spaceId: string, branchId: string, key: string, name: string) =>
    apiFetch<ContratDetail>(
      `/api/spaces/${spaceId}/branches/${branchId}/contrats/${encodeURIComponent(key)}/versions/${encodeURIComponent(name)}`,
      { method: 'DELETE' },
    ),
  getContratVersion: (spaceId: string, branchId: string, key: string, name: string) =>
    apiFetch<ContratVersionContent>(
      `/api/spaces/${spaceId}/branches/${branchId}/contrats/${encodeURIComponent(key)}/versions/${encodeURIComponent(name)}`,
    ),
  getContratDiffusion: (spaceId: string, branchId: string, key: string) =>
    apiFetch<ContratDiffusion>(`/api/spaces/${spaceId}/branches/${branchId}/contrats/${encodeURIComponent(key)}/diffusion`),
  shareContrat: (spaceId: string, branchId: string, key: string) =>
    apiFetch<ContratDiffusion>(`/api/spaces/${spaceId}/branches/${branchId}/contrats/${encodeURIComponent(key)}/diffusion`, {
      method: 'POST',
    }),
  unshareContrat: (spaceId: string, branchId: string, key: string) =>
    apiFetch<ContratDiffusion>(`/api/spaces/${spaceId}/branches/${branchId}/contrats/${encodeURIComponent(key)}/diffusion`, {
      method: 'DELETE',
    }),
  /** Le PDF d'une version (ticket 93a2df79), mis en pages par le serveur. */
  contratVersionPdfUrl: (spaceId: string, branchId: string, key: string, name: string) =>
    `/api/spaces/${spaceId}/branches/${branchId}/contrats/${encodeURIComponent(key)}/versions/${encodeURIComponent(name)}/pdf`,
  /** Joindre un fichier au contrat (Gael, 24/12/2026) : tout type, 10 Mo au plus. */
  attachContratDocument: (
    spaceId: string,
    branchId: string,
    key: string,
    body: { key: string; subject: string; version: string; file: File },
  ) => {
    const form = new FormData()
    form.append('document', body.key)
    form.append('subject', body.subject)
    form.append('version', body.version)
    form.append('file', body.file, body.file.name)
    return apiUpload<ContratDetail>(
      `/api/spaces/${spaceId}/branches/${branchId}/contrats/${encodeURIComponent(key)}/fichiers-joints`,
      form,
      'POST',
    )
  },
  /** Remplacer le fichier d'un document joint : il prend le nom du nouveau fichier. */
  replaceContratAttachment: (spaceId: string, branchId: string, key: string, document: string, file: File) => {
    const form = new FormData()
    form.append('file', file, file.name)
    return apiUpload<ContratDetail>(
      `/api/spaces/${spaceId}/branches/${branchId}/contrats/${encodeURIComponent(key)}/documents/${encodeURIComponent(document)}/fichier`,
      form,
    )
  },
  /** Le fichier d'un document joint, tel quel, sous son nom d'origine. */
  contratAttachmentUrl: (spaceId: string, branchId: string, key: string, document: string) =>
    `/api/spaces/${spaceId}/branches/${branchId}/contrats/${encodeURIComponent(key)}/documents/${encodeURIComponent(document)}/fichier`,
  /** Le PDF d'un document du contrat seul (Gael, 24/12/2026), mis en pages par le serveur. */
  contratDocumentPdfUrl: (spaceId: string, branchId: string, key: string, document: string) =>
    `/api/spaces/${spaceId}/branches/${branchId}/contrats/${encodeURIComponent(key)}/documents/${encodeURIComponent(document)}/pdf`,
  contratVersionDownloadUrl: (spaceId: string, branchId: string, key: string, name: string) =>
    `/api/spaces/${spaceId}/branches/${branchId}/contrats/${encodeURIComponent(key)}/versions/${encodeURIComponent(name)}/telecharger`,
  addContratDocument: (
    spaceId: string,
    branchId: string,
    key: string,
    body: { key: string; subject: string; version: string; source?: string; path?: string },
  ) =>
    apiFetch<ContratDetail>(
      `/api/spaces/${spaceId}/branches/${branchId}/contrats/${encodeURIComponent(key)}/documents`,
      { method: 'POST', body: JSON.stringify(body) },
    ),
  updateContratDocument: (
    spaceId: string,
    branchId: string,
    key: string,
    documentKey: string,
    body: { subject: string; version: string },
  ) =>
    apiFetch<ContratDetail>(
      `/api/spaces/${spaceId}/branches/${branchId}/contrats/${encodeURIComponent(key)}/documents/${encodeURIComponent(documentKey)}`,
      { method: 'PATCH', body: JSON.stringify(body) },
    ),
  getContratDocument: (spaceId: string, branchId: string, key: string, documentKey: string) =>
    apiFetch<ContratDocumentContent>(
      `/api/spaces/${spaceId}/branches/${branchId}/contrats/${encodeURIComponent(key)}/documents/${encodeURIComponent(documentKey)}`,
    ),
  writeContratDocument: (spaceId: string, branchId: string, key: string, documentKey: string, text: string) =>
    apiFetch<ContratDetail>(
      `/api/spaces/${spaceId}/branches/${branchId}/contrats/${encodeURIComponent(key)}/documents/${encodeURIComponent(documentKey)}/texte`,
      { method: 'PUT', body: JSON.stringify({ text }) },
    ),
  removeContratDocument: (spaceId: string, branchId: string, key: string, documentKey: string) =>
    apiFetch<ContratDetail>(
      `/api/spaces/${spaceId}/branches/${branchId}/contrats/${encodeURIComponent(key)}/documents/${encodeURIComponent(documentKey)}`,
      { method: 'DELETE' },
    ),
  // --- Définitions d'entreprise (ticket 2b3be079) ----------------------------
  /** `q` : terme, synonymes et texte, sans casse ni accents ; `domain` : ce domaine seul. */
  /** `object` (`type/CLÉ`) : les définitions qui citent cet objet (fiche de l'objet, ticket 8b25f7c6) ;
   *  `datasetDomain`, `assetSource` + `assetPath` : celles qui citent un dataset de ce domaine, un
   *  champ de cet asset (ticket 68678a0d). */
  listDefinitions: (
    spaceId: string,
    branchId: string,
    filters: { q?: string; domain?: string; object?: string; datasetDomain?: string; assetSource?: string; assetPath?: string } = {},
  ) => {
    const params = new URLSearchParams()
    if (filters.q) params.set('q', filters.q)
    if (filters.domain) params.set('domain', filters.domain)
    if (filters.object) params.set('object', filters.object)
    if (filters.datasetDomain) params.set('dataset_domain', filters.datasetDomain)
    if (filters.assetSource) params.set('asset_source', filters.assetSource)
    if (filters.assetPath) params.set('asset_path', filters.assetPath)
    const query = params.toString()
    return apiFetch<DefinitionList>(`/api/spaces/${spaceId}/branches/${branchId}/definitions${query ? `?${query}` : ''}`)
  },
  getDefinition: (spaceId: string, branchId: string, key: string) =>
    apiFetch<DefinitionDetail>(`/api/spaces/${spaceId}/branches/${branchId}/definitions/${encodeURIComponent(key)}`),
  /** « Employé dans » : documents rédigés des contrats et objets de la cartographie dont le texte emploie le terme (ticket c56a976a). */
  getDefinitionUsages: (spaceId: string, branchId: string, key: string) =>
    apiFetch<DefinitionUsages>(`/api/spaces/${spaceId}/branches/${branchId}/definitions/${encodeURIComponent(key)}/emplois`),
  createDefinition: (spaceId: string, branchId: string, body: DefinitionFields & { key: string }) =>
    apiFetch<DefinitionDetail>(`/api/spaces/${spaceId}/branches/${branchId}/definitions`, {
      method: 'POST',
      body: JSON.stringify(body),
    }),
  updateDefinition: (spaceId: string, branchId: string, key: string, body: DefinitionFields) =>
    apiFetch<DefinitionDetail>(`/api/spaces/${spaceId}/branches/${branchId}/definitions/${encodeURIComponent(key)}`, {
      method: 'PUT',
      body: JSON.stringify(body),
    }),
  deleteDefinition: (spaceId: string, branchId: string, key: string) =>
    apiFetch<void>(`/api/spaces/${spaceId}/branches/${branchId}/definitions/${encodeURIComponent(key)}`, {
      method: 'DELETE',
    }),
  /** Colonnes et filtres de la liste du glossaire (ticket ab5251cb) : les propriétés du
   *  modèle des définitions et, par clé de définition, ses valeurs non vides. */
  getDefinitionColumns: (spaceId: string, branchId: string) =>
    apiFetch<Pick<CartoObjectColumns, 'properties' | 'values'>>(
      `/api/spaces/${spaceId}/branches/${branchId}/definitions/-/modele/colonnes`,
    ),
  /** Le modèle des définitions (ticket 9e8b6b9c), dans la vue de la personne. */
  getDefinitionModel: (spaceId: string, branchId: string) =>
    apiFetch<DefinitionModel>(`/api/spaces/${spaceId}/branches/${branchId}/definitions/-/modele`),
  getManagedCultures: (spaceId: string, branchId: string) =>
    apiFetch<ManagedCultures>(`/api/spaces/${spaceId}/branches/${branchId}/definitions/-/cultures`),
  /** Enregistre la liste dans le brouillon ; vide : le réglage est retiré (toutes les cultures). */
  saveManagedCultures: (spaceId: string, branchId: string, cultures: string[]) =>
    apiFetch<ManagedCultures>(`/api/spaces/${spaceId}/branches/${branchId}/definitions/-/cultures`, {
      method: 'PUT',
      body: JSON.stringify({ cultures }),
    }),
  /** Enregistre le modèle dans le brouillon ; `proprietes` absents : ceux du fichier suivent.
   *  `dropRemoved` (ticket 193337c5) : vrai, une propriété retirée perd ses valeurs (confirmé à l'écran). */
  saveDefinitionModel: (
    spaceId: string,
    branchId: string,
    schema: Record<string, unknown>,
    proprietes?: Record<string, Record<string, unknown>>,
    dropRemoved = false,
  ) =>
    apiFetch<DefinitionModel>(`/api/spaces/${spaceId}/branches/${branchId}/definitions/-/modele`, {
      method: 'PUT',
      body: JSON.stringify({ schema, ...(proprietes ? { proprietes } : {}), ...(dropRemoved ? { drop_removed: true } : {}) }),
    }),
  /** Langue détectée et pluriels d'une définition en cours de saisie, calculés par le serveur (tickets 071aa423 et 85b7abe2). */
  previewDefinitionPlurals: (spaceId: string, branchId: string, body: DefinitionPluralsRequest) =>
    apiFetch<DefinitionPluralsPreview>(`/api/spaces/${spaceId}/branches/${branchId}/definitions/apercu`, {
      method: 'POST',
      body: JSON.stringify(body),
    }),
  // --- Espace Documentation (ticket ecd59686) --------------------------------
  /** L'arborescence de `documentation/` : répertoires, documents, problèmes de lecture. */
  getDocumentationTree: (spaceId: string, branchId: string) =>
    apiFetch<DocumentationTree>(`/api/spaces/${spaceId}/branches/${branchId}/documentation`),
  getDocumentationDocument: (spaceId: string, branchId: string, id: string) =>
    apiFetch<DocumentationDocumentDetail>(
      `/api/spaces/${spaceId}/branches/${branchId}/documentation/documents/${documentationIdPath(id)}`,
    ),
  /** Un document local (Markdown ; sans texte, il commence par son titre) ou un lien externe. */
  createDocumentationDocument: (
    spaceId: string,
    branchId: string,
    body: { directory: string; slug: string; nature: 'local' | 'link'; title: string; text?: string; url?: string },
  ) =>
    apiFetch<DocumentationDocumentDetail>(`/api/spaces/${spaceId}/branches/${branchId}/documentation/documents`, {
      method: 'POST',
      body: JSON.stringify(body),
    }),
  /** Le texte d'un document local, ou le titre et l'URL d'un lien externe. */
  updateDocumentationDocument: (
    spaceId: string,
    branchId: string,
    id: string,
    body: { text?: string; title?: string; url?: string },
  ) =>
    apiFetch<DocumentationDocumentDetail>(
      `/api/spaces/${spaceId}/branches/${branchId}/documentation/documents/${documentationIdPath(id)}`,
      { method: 'PUT', body: JSON.stringify(body) },
    ),
  deleteDocumentationDocument: (spaceId: string, branchId: string, id: string) =>
    apiFetch<void>(`/api/spaces/${spaceId}/branches/${branchId}/documentation/documents/${documentationIdPath(id)}`, {
      method: 'DELETE',
    }),
  /** Déplace un document dans un autre répertoire (vide : la racine). */
  moveDocumentationDocument: (spaceId: string, branchId: string, id: string, directory: string) =>
    apiFetch<DocumentationDocumentDetail>(`/api/spaces/${spaceId}/branches/${branchId}/documentation/deplacements`, {
      method: 'POST',
      body: JSON.stringify({ id, directory }),
    }),
  /** « Copier dans la documentation » (ticket b390e4c0) : un document de raw (`path` : son
   *  chemin dans le dépôt de la source) copié dans un répertoire, en gardant sa liaison. */
  copyRawToDocumentation: (
    spaceId: string,
    branchId: string,
    body: { source: string; path: string; directory: string; slug: string },
  ) =>
    apiFetch<DocumentationDocumentDetail>(`/api/spaces/${spaceId}/branches/${branchId}/documentation/copies`, {
      method: 'POST',
      body: JSON.stringify(body),
    }),
  /** « Rafraîchir » : la copie reprend le contenu de son original, à la demande. */
  refreshDocumentationCopy: (spaceId: string, branchId: string, id: string) =>
    apiFetch<DocumentationDocumentDetail>(`/api/spaces/${spaceId}/branches/${branchId}/documentation/rafraichissements`, {
      method: 'POST',
      body: JSON.stringify({ id }),
    }),
  createDocumentationDirectory: (spaceId: string, branchId: string, body: { parent: string; slug: string; title: string }) =>
    apiFetch<DocumentationDirectory>(`/api/spaces/${spaceId}/branches/${branchId}/documentation/repertoires`, {
      method: 'POST',
      body: JSON.stringify(body),
    }),
  /** Renommer un répertoire change son nom affiché, jamais son slug. */
  renameDocumentationDirectory: (spaceId: string, branchId: string, id: string, title: string) =>
    apiFetch<DocumentationDirectory>(
      `/api/spaces/${spaceId}/branches/${branchId}/documentation/repertoires/${documentationIdPath(id)}`,
      { method: 'PUT', body: JSON.stringify({ title }) },
    ),
  /** Un répertoire non vide ne se supprime qu'avec `recursive` (après confirmation). */
  deleteDocumentationDirectory: (spaceId: string, branchId: string, id: string, recursive = false) =>
    apiFetch<void>(
      `/api/spaces/${spaceId}/branches/${branchId}/documentation/repertoires/${documentationIdPath(id)}${recursive ? '?recursive=true' : ''}`,
      { method: 'DELETE' },
    ),
  // --- Menu « Thèmes » (ticket eae7f3df) --------------------------------------
  /** Les thèmes de l'espace, triés par label, et les problèmes de lecture de `themes/`. */
  listThemes: (spaceId: string, branchId: string) =>
    apiFetch<{ themes: ThemeSummary[]; problems: ThemeProblem[] }>(`/api/spaces/${spaceId}/branches/${branchId}/themes`),
  getTheme: (spaceId: string, branchId: string, slug: string) =>
    apiFetch<ThemeDetail>(`/api/spaces/${spaceId}/branches/${branchId}/themes/${encodeURIComponent(slug)}`),
  createTheme: (spaceId: string, branchId: string, body: { slug: string; label: string; description: string }) =>
    apiFetch<ThemeDetail>(`/api/spaces/${spaceId}/branches/${branchId}/themes`, {
      method: 'POST',
      body: JSON.stringify(body),
    }),
  /** Le label, la description, ou les deux ; le slug ne change pas. */
  updateTheme: (spaceId: string, branchId: string, slug: string, body: { label?: string; description?: string }) =>
    apiFetch<ThemeDetail>(`/api/spaces/${spaceId}/branches/${branchId}/themes/${encodeURIComponent(slug)}`, {
      method: 'PUT',
      body: JSON.stringify(body),
    }),
  /** Supprime le thème et ses documents locaux ; jamais un élément référencé. */
  deleteTheme: (spaceId: string, branchId: string, slug: string) =>
    apiFetch<void>(`/api/spaces/${spaceId}/branches/${branchId}/themes/${encodeURIComponent(slug)}`, {
      method: 'DELETE',
    }),
  /** La recherche globale (fenêtre Ctrl+K) dans la vue de la branche : `section` limite
   *  les résultats à une section (les autres gardent leur total), `limit` par section. */
  globalSearch: (spaceId: string, branchId: string, query: string, options: { section?: string; limit?: number } = {}) => {
    const params = new URLSearchParams({ q: query })
    if (options.section) params.set('section', options.section)
    if (options.limit) params.set('limit', String(options.limit))
    return apiFetch<GlobalSearchResponse>(`/api/spaces/${spaceId}/branches/${branchId}/recherche?${params.toString()}`)
  },
  /** La recherche de la fenêtre « Ajouter », tous types confondus (`types` : n'en chercher que certains). */
  searchThemeCandidates: (spaceId: string, branchId: string, slug: string, query: string, types: string[] = []) => {
    const params = new URLSearchParams()
    if (query.trim()) params.set('q', query.trim())
    for (const type of types) params.append('type', type)
    const suffix = params.toString()
    return apiFetch<ThemeCandidates>(
      `/api/spaces/${spaceId}/branches/${branchId}/themes/${encodeURIComponent(slug)}/candidats${suffix ? `?${suffix}` : ''}`,
    )
  },
  /** Ajoute des références au manifeste du thème (tout ou rien) ; rend le thème. */
  addThemeReferences: (spaceId: string, branchId: string, slug: string, references: ThemeReference[]) =>
    apiFetch<ThemeDetail>(`/api/spaces/${spaceId}/branches/${branchId}/themes/${encodeURIComponent(slug)}/references`, {
      method: 'POST',
      body: JSON.stringify({ references: references.map(({ type, id }) => ({ type, id })) }),
    }),
  /** « Retirer du thème » : efface la référence, jamais l'élément ; rend le thème. */
  removeThemeReference: (spaceId: string, branchId: string, slug: string, reference: ThemeReference) =>
    apiFetch<ThemeDetail>(`/api/spaces/${spaceId}/branches/${branchId}/themes/${encodeURIComponent(slug)}/retraits`, {
      method: 'POST',
      body: JSON.stringify({ type: reference.type, id: reference.id }),
    }),
  /** « Ajouter dans un thème » (ticket c3b4d25d) : tous les thèmes, et ceux qui contiennent déjà l'élément. */
  getThemeMemberships: (spaceId: string, branchId: string, reference: ThemeReference) =>
    apiFetch<ThemeMemberships>(
      `/api/spaces/${spaceId}/branches/${branchId}/themes/-/appartenances?${new URLSearchParams({ type: reference.type, id: reference.id }).toString()}`,
    ),
  /** Range l'élément dans les thèmes cités, et dans eux seuls : ajouté ici, retiré là, d'une
   *  seule écriture. Retirer efface le lien, jamais l'élément. */
  setThemeMemberships: (spaceId: string, branchId: string, reference: ThemeReference, themes: string[]) =>
    apiFetch<ThemeMemberships>(`/api/spaces/${spaceId}/branches/${branchId}/themes/-/appartenances`, {
      method: 'PUT',
      body: JSON.stringify({ type: reference.type, id: reference.id, themes }),
    }),
  getThemeLocalDocument: (spaceId: string, branchId: string, slug: string, document: string) =>
    apiFetch<ThemeLocalDocumentDetail>(
      `/api/spaces/${spaceId}/branches/${branchId}/themes/${encodeURIComponent(slug)}/documents/${encodeURIComponent(document)}`,
    ),
  /** Crée un document local au thème, rangé dans `themes/<slug>/` (ticket 628de858) : sans
   *  texte, il commence par son titre. */
  createThemeLocalDocument: (spaceId: string, branchId: string, slug: string, body: { slug: string; title: string }) =>
    apiFetch<ThemeLocalDocumentDetail & { revision: string | null }>(
      `/api/spaces/${spaceId}/branches/${branchId}/themes/${encodeURIComponent(slug)}/documents`,
      { method: 'POST', body: JSON.stringify(body) },
    ),
  /** Enregistre le texte d'un document local au thème. */
  updateThemeLocalDocument: (spaceId: string, branchId: string, slug: string, document: string, text: string) =>
    apiFetch<ThemeLocalDocumentDetail & { revision: string | null }>(
      `/api/spaces/${spaceId}/branches/${branchId}/themes/${encodeURIComponent(slug)}/documents/${encodeURIComponent(document)}`,
      { method: 'PUT', body: JSON.stringify({ text }) },
    ),
  /** Un document local n'existe que dans son thème : le retirer le supprime. */
  deleteThemeLocalDocument: (spaceId: string, branchId: string, slug: string, document: string) =>
    apiFetch<void>(
      `/api/spaces/${spaceId}/branches/${branchId}/themes/${encodeURIComponent(slug)}/documents/${encodeURIComponent(document)}`,
      { method: 'DELETE' },
    ),
  // --- Contrats d'import (ticket 7b164d3f) ------------------------------------
  listImportContracts: (spaceId: string, branchId: string) =>
    apiFetch<{ contracts: ImportContractItem[]; problems: ContratProblem[]; formats: ImportContractFormat[] }>(
      `/api/spaces/${spaceId}/branches/${branchId}/contrats-imports`,
    ),
  /** Les opérations d'un contrat d'import OpenAPI, requêtes préremplies (ticket cca4fc61). */
  listImportContractOperations: (spaceId: string, branchId: string, key: string) =>
    apiFetch<{ key: string; operations: ImportContractOperation[] }>(
      `/api/spaces/${spaceId}/branches/${branchId}/contrats-imports/${encodeURIComponent(key)}/operations`,
    ),
  analyzeImportContract: (spaceId: string, branchId: string, body: { filename: string; content: string; key?: string }) =>
    apiFetch<ImportContractAnalysis>(`/api/spaces/${spaceId}/branches/${branchId}/contrats-imports/analyser`, {
      method: 'POST',
      body: JSON.stringify(body),
    }),
  createImportContract: (
    spaceId: string,
    branchId: string,
    body: { key: string; name: string; version: string; filename: string; content: string },
  ) =>
    apiFetch<ImportContractItem>(`/api/spaces/${spaceId}/branches/${branchId}/contrats-imports`, {
      method: 'POST',
      body: JSON.stringify(body),
    }),
  depositImportContractVersion: (
    spaceId: string,
    branchId: string,
    key: string,
    name: string,
    body: { filename: string; content: string; replace: boolean },
  ) =>
    apiFetch<ImportContractItem>(
      `/api/spaces/${spaceId}/branches/${branchId}/contrats-imports/${encodeURIComponent(key)}/versions/${encodeURIComponent(name)}`,
      { method: 'PUT', body: JSON.stringify(body) },
    ),
  importContractDownloadUrl: (spaceId: string, branchId: string, key: string, name: string) =>
    `/api/spaces/${spaceId}/branches/${branchId}/contrats-imports/${encodeURIComponent(key)}/versions/${encodeURIComponent(name)}/telecharger`,
  deleteImportContract: (spaceId: string, branchId: string, key: string) =>
    apiFetch<void>(`/api/spaces/${spaceId}/branches/${branchId}/contrats-imports/${encodeURIComponent(key)}`, {
      method: 'DELETE',
    }),
  deleteCartoDecision: (spaceId: string, branchId: string, key: string) =>
    apiFetch<{ deleted: string; revision: string | null }>(
      `/api/spaces/${spaceId}/branches/${branchId}/cartographie/decisions/${encodeURIComponent(key)}`,
      { method: 'DELETE' },
    ),
  /** La boîte à outils de l'éditeur BPMN : « Liés au processus », puis les autres. */
  getCartoProcessToolbox: (spaceId: string, branchId: string, key: string) =>
    apiFetch<{ detail_of: string | null; groupes: CartoToolGroup[] }>(
      `/api/spaces/${spaceId}/branches/${branchId}/cartographie/processus/${encodeURIComponent(key)}/outils`,
    ),
  dropCartoProcessObject: (spaceId: string, branchId: string, key: string, objectKey: string, collaboration: string) =>
    apiFetch<CartoBpmnDrop>(
      `/api/spaces/${spaceId}/branches/${branchId}/cartographie/processus/${encodeURIComponent(key)}/pose/${cartoRefPath(objectKey)}?collaboration=${encodeURIComponent(collaboration)}`,
    ),
  listCartoProcessAttachable: (spaceId: string, branchId: string, key: string, element: string) =>
    apiFetch<{ element: string; objets: CartoBpmnObject[] } & CartoAttachAdmitted>(
      `/api/spaces/${spaceId}/branches/${branchId}/cartographie/processus/${encodeURIComponent(key)}/rattachables?element=${encodeURIComponent(element)}`,
    ),
  /** `description` (ticket 000d3a27) : absente, le XML rendu par le composant fait foi ; vide, elle est retirée. */
  saveCartoProcess: (spaceId: string, branchId: string, key: string, content: string, description?: string) =>
    apiFetch<CartoProcessSummary & { revision: string | null }>(`/api/spaces/${spaceId}/branches/${branchId}/cartographie/processus/${encodeURIComponent(key)}`, {
      method: 'PUT',
      body: JSON.stringify({ content, description }),
    }),
  createCartoType: (
    spaceId: string,
    branchId: string,
    body: { label: string; slug: string; archimate: string; details?: CartoDetails; trigram?: string; description?: string },
  ) =>
    apiFetch<{ type: CartoTypeSummary; revision: string | null }>(
      `/api/spaces/${spaceId}/branches/${branchId}/cartographie/types`,
      { method: 'POST', body: JSON.stringify(body) },
    ),
  previewReferentielModel: (spaceId: string, branchId: string, name: string, model: Record<string, unknown>) =>
    apiFetch<ReferentielModelPreview>(
      `/api/spaces/${spaceId}/branches/${branchId}/referentiels/${encodeURIComponent(name)}/modele/apercu`,
      { method: 'POST', body: JSON.stringify({ model }) },
    ),
  // Ticket e2518639 : supprime le référentiel dans le brouillon (refus `referentiel_in_use`).
  deleteReferentiel: (spaceId: string, branchId: string, name: string) =>
    apiFetch<{ deleted: string; revision: string | null }>(
      `/api/spaces/${spaceId}/branches/${branchId}/referentiels/${encodeURIComponent(name)}`,
      { method: 'DELETE' },
    ),
  saveReferentielModel: (
    spaceId: string,
    branchId: string,
    name: string,
    model: Record<string, unknown>,
    // Ticket 2cdb871a : absents, les réglages du fichier d'extension suivent le modèle ;
    // présents, ils les remplacent.
    proprietes?: Record<string, Record<string, unknown>>,
  ) =>
    apiFetch<ReferentielDetail>(
      `/api/spaces/${spaceId}/branches/${branchId}/referentiels/${encodeURIComponent(name)}/modele`,
      { method: 'PUT', body: JSON.stringify({ model, ...(proprietes ? { proprietes } : {}) }) },
    ),
  // Ticket 1341837e : les icônes pour « Personnaliser l'affichage » (null : référentiel absent).
  getReferentielDisplay: (spaceId: string, branchId: string, name: string) =>
    apiFetch<{ icons: { code: string; label: string; svg: string }[] | null }>(
      `/api/spaces/${spaceId}/branches/${branchId}/referentiels/${encodeURIComponent(name)}/affichage`,
    ),
  // « Tester sur » d'une condition d'affichage (ticket 10b654fa) : l'objet tel que le
  // voit la grille ; « affichée », « cachée », ou l'erreur du moteur.
  // L'évaluation en direct d'une grille en édition (ticket b808461a).
  evaluateConditions: (conditions: Record<string, string>, objet: Record<string, unknown>) =>
    apiFetch<ConditionState>('/api/jslt-conditions', { method: 'POST', body: JSON.stringify({ conditions, objet }) }),
  testCondition: (expression: string, objet: Record<string, unknown>) =>
    apiFetch<{ affichee: boolean | null; erreur: string | null }>('/api/jslt-condition', {
      method: 'POST',
      body: JSON.stringify({ expression, objet }),
    }),
  getReferentielValues: (spaceId: string, branchId: string, name: string) =>
    apiFetch<{
      values: Record<string, unknown>[]
      count: number
      conditions?: ConditionState[]
      /** Référentiel visé → ses valeurs, pour les champs contraints (ticket f3363062). */
      choices?: Record<string, ReferentielChoices>
    }>(
      `/api/spaces/${spaceId}/branches/${branchId}/referentiels/${encodeURIComponent(name)}/valeurs`,
    ),
  // `warnings` : valeurs absentes de leur référentiel visé mais déjà là (ticket f3363062),
  // signalées sans bloquer l'enregistrement.
  verifyReferentielValues: (spaceId: string, branchId: string, name: string, values: Record<string, unknown>[]) =>
    apiFetch<{ ok: boolean; problems: ReferentielProblem[]; warnings?: ReferentielProblem[] }>(
      `/api/spaces/${spaceId}/branches/${branchId}/referentiels/${encodeURIComponent(name)}/valeurs/verification`,
      { method: 'POST', body: JSON.stringify({ values }) },
    ),
  // La liste complète : écrite dans le brouillon, triée par clé, par la brique « format ».
  saveReferentielValues: (spaceId: string, branchId: string, name: string, values: Record<string, unknown>[]) =>
    apiFetch<{ values: Record<string, unknown>[]; count: number; revision: string | null }>(
      `/api/spaces/${spaceId}/branches/${branchId}/referentiels/${encodeURIComponent(name)}/valeurs`,
      { method: 'PUT', body: JSON.stringify({ values }) },
    ),
  referentielHistory: (spaceId: string, branchId: string, name: string) =>
    apiFetch<{ commits: ReferentielCommit[] }>(
      `/api/spaces/${spaceId}/branches/${branchId}/referentiels/${encodeURIComponent(name)}/historique`,
    ),
  listDomains: (spaceId: string, branchId: string) =>
    apiFetch<{ domains: DomainSummary[] }>(`/api/spaces/${spaceId}/branches/${branchId}/domains`),
  getDomain: (spaceId: string, branchId: string, name: string) =>
    apiFetch<DomainDetail>(
      `/api/spaces/${spaceId}/branches/${branchId}/domains/${encodeURIComponent(name)}`,
    ),
  // Document Ossie complet du domaine, assemblé à la demande et jamais écrit (ticket 02705240).
  getDomainOssieDocument: (spaceId: string, branchId: string, name: string, kind: DomainOssieKind) =>
    apiGetBlob(
      `/api/spaces/${spaceId}/branches/${branchId}/domains/${encodeURIComponent(name)}/ossie-document?kind=${kind}`,
    ),
  // `view` impose la vue lue (cliché d'un diagramme de datasets, ticket 91a40b5e) : la version
  // publiée pour le prendre, le brouillon pour le recalculer à la publication.
  getDomainDiagram: (spaceId: string, branchId: string, name: string, view?: SnapshotSource) =>
    apiFetch<DomainDiagram>(
      `/api/spaces/${spaceId}/branches/${branchId}/domains/${encodeURIComponent(name)}/diagram${view ? `?view=${view}` : ''}`,
    ),
  /** Le JSON Schema du dataset de clé `key` : ce que rend le délégué `schemaResolver` du
   *  composant pour une entité « par référence ». */
  getDomainDiagramSchema: (spaceId: string, branchId: string, name: string, key: string, view?: SnapshotSource) =>
    apiFetch<Record<string, unknown>>(
      `/api/spaces/${spaceId}/branches/${branchId}/domains/${encodeURIComponent(name)}/diagram/schema?cle=${encodeURIComponent(key)}${view ? `&view=${view}` : ''}`,
    ),
  /** Le diagramme consultable depuis un dataset : lui et ses voisins directs (947f7416). */
  getDatasetDiagram: (spaceId: string, branchId: string, name: string, dataset: string, view?: SnapshotSource) =>
    apiFetch<DomainDiagram>(
      `/api/spaces/${spaceId}/branches/${branchId}/domains/${encodeURIComponent(name)}/datasets/${encodeURIComponent(dataset)}/diagram${view ? `?view=${view}` : ''}`,
    ),
  /** Range la mise en page du diagramme du domaine entier (toutes les places : elles
   *  remplacent celles qui étaient rangées). Seul `domaines/<domaine>.class.yaml` change. */
  saveDomainDiagramLayout: (spaceId: string, branchId: string, name: string, positions: DiagramPositions) =>
    apiFetch<unknown>(
      `/api/spaces/${spaceId}/branches/${branchId}/domains/${encodeURIComponent(name)}/diagram/layout`,
      { method: 'PUT', body: JSON.stringify({ positions }) },
    ),
  /** Range la mise en page du diagramme d'un dataset (`domaines/<domaine>.<nom>.class.yaml`). */
  saveDatasetDiagramLayout: (spaceId: string, branchId: string, name: string, dataset: string, positions: DiagramPositions) =>
    apiFetch<unknown>(
      `/api/spaces/${spaceId}/branches/${branchId}/domains/${encodeURIComponent(name)}/datasets/${encodeURIComponent(dataset)}/diagram/layout`,
      { method: 'PUT', body: JSON.stringify({ positions }) },
    ),
  /** Diagrammes ajoutés à un domaine (579e0064). */
  listClassDiagrams: (spaceId: string, branchId: string, name: string) =>
    apiFetch<AddedDiagramList>(
      `/api/spaces/${spaceId}/branches/${branchId}/domains/${encodeURIComponent(name)}/class-diagrams`,
    ),
  getClassDiagram: (spaceId: string, branchId: string, name: string, slug: string, view?: SnapshotSource) =>
    apiFetch<AddedDiagram>(
      `/api/spaces/${spaceId}/branches/${branchId}/domains/${encodeURIComponent(name)}/class-diagrams/${encodeURIComponent(slug)}${view ? `?view=${view}` : ''}`,
    ),
  createClassDiagram: (spaceId: string, branchId: string, name: string, body: AddedDiagramInput) =>
    apiFetch<AddedDiagram>(
      `/api/spaces/${spaceId}/branches/${branchId}/domains/${encodeURIComponent(name)}/class-diagrams`,
      { method: 'POST', body: JSON.stringify(body) },
    ),
  /** Range le diagramme en entier (nom, datasets choisis et positions, liens propres). */
  saveClassDiagram: (spaceId: string, branchId: string, name: string, slug: string, body: AddedDiagramInput) =>
    apiFetch<AddedDiagram>(
      `/api/spaces/${spaceId}/branches/${branchId}/domains/${encodeURIComponent(name)}/class-diagrams/${encodeURIComponent(slug)}`,
      { method: 'PUT', body: JSON.stringify(body) },
    ),
  /** Range les positions d'un diagramme ajouté, rien d'autre (ticket 2edcc93e). */
  saveClassDiagramLayout: (spaceId: string, branchId: string, name: string, slug: string, positions: DiagramPositions) =>
    apiFetch<AddedDiagram>(
      `/api/spaces/${spaceId}/branches/${branchId}/domains/${encodeURIComponent(name)}/class-diagrams/${encodeURIComponent(slug)}/layout`,
      { method: 'PUT', body: JSON.stringify({ positions }) },
    ),
  deleteClassDiagram: (spaceId: string, branchId: string, name: string, slug: string) =>
    apiFetch<void>(
      `/api/spaces/${spaceId}/branches/${branchId}/domains/${encodeURIComponent(name)}/class-diagrams/${encodeURIComponent(slug)}`,
      { method: 'DELETE' },
    ),
  createDomain: (
    spaceId: string,
    branchId: string,
    body: { name: string; label: string; description: string },
  ) =>
    apiFetch<DomainSummary>(`/api/spaces/${spaceId}/branches/${branchId}/domains`, {
      method: 'POST',
      body: JSON.stringify(body),
    }),
  // Libellé et description seulement : le slug ne change pas (ticket 82fc14f6).
  editDomain: (spaceId: string, branchId: string, name: string, body: { label: string; description: string }) =>
    apiFetch<DomainSummary>(`/api/spaces/${spaceId}/branches/${branchId}/domains/${encodeURIComponent(name)}`, {
      method: 'PATCH',
      body: JSON.stringify(body),
    }),
  deleteDomain: (spaceId: string, branchId: string, name: string) =>
    apiFetch<void>(`/api/spaces/${spaceId}/branches/${branchId}/domains/${encodeURIComponent(name)}`, {
      method: 'DELETE',
    }),
  // Relations et références d'un domaine à la main (ticket 4e856094).
  createDomainRelationship: (spaceId: string, branchId: string, name: string, body: DomainRelationship) =>
    apiFetch<DomainDetail>(`/api/spaces/${spaceId}/branches/${branchId}/domains/${encodeURIComponent(name)}/relationships`, {
      method: 'POST',
      body: JSON.stringify(body),
    }),
  saveDomainRelationship: (spaceId: string, branchId: string, name: string, current: string, body: DomainRelationship) =>
    apiFetch<DomainDetail>(
      `/api/spaces/${spaceId}/branches/${branchId}/domains/${encodeURIComponent(name)}/relationships/${encodeURIComponent(current)}`,
      { method: 'PUT', body: JSON.stringify(body) },
    ),
  deleteDomainRelationship: (spaceId: string, branchId: string, name: string, relationship: string) =>
    apiFetch<DomainDetail>(
      `/api/spaces/${spaceId}/branches/${branchId}/domains/${encodeURIComponent(name)}/relationships/${encodeURIComponent(relationship)}`,
      { method: 'DELETE' },
    ),
  deleteDomainReference: (spaceId: string, branchId: string, name: string, reference: string) =>
    apiFetch<DomainDetail>(
      `/api/spaces/${spaceId}/branches/${branchId}/domains/${encodeURIComponent(name)}/references/${encodeURIComponent(reference)}`,
      { method: 'DELETE' },
    ),
  // Métriques de modèle (ticket 68acadff).
  createDomainMetric: (spaceId: string, branchId: string, name: string, body: DomainMetric) =>
    apiFetch<DomainDetail>(
      `/api/spaces/${spaceId}/branches/${branchId}/domains/${encodeURIComponent(name)}/metrics`,
      { method: 'POST', body: JSON.stringify(body) },
    ),
  saveDomainMetric: (spaceId: string, branchId: string, name: string, metric: string, body: DomainMetric) =>
    apiFetch<DomainDetail>(
      `/api/spaces/${spaceId}/branches/${branchId}/domains/${encodeURIComponent(name)}/metrics/${encodeURIComponent(metric)}`,
      { method: 'PUT', body: JSON.stringify(body) },
    ),
  deleteDomainMetric: (spaceId: string, branchId: string, name: string, metric: string) =>
    apiFetch<DomainDetail>(
      `/api/spaces/${spaceId}/branches/${branchId}/domains/${encodeURIComponent(name)}/metrics/${encodeURIComponent(metric)}`,
      { method: 'DELETE' },
    ),
  // Reprendre des champs disponibles de l'asset dans un dataset dérivé (ticket f4cf2f77).
  addDomainDatasetFields: (
    spaceId: string,
    branchId: string,
    name: string,
    dataset: string,
    fields: string[],
  ) =>
    apiFetch<{ ok: boolean; fields: string[] }>(
      `/api/spaces/${spaceId}/branches/${branchId}/domains/${encodeURIComponent(name)}/datasets/${encodeURIComponent(dataset)}/fields`,
      { method: 'POST', body: JSON.stringify({ fields }) },
    ),
  removeDomainDataset: (spaceId: string, branchId: string, name: string, dataset: string) =>
    apiFetch<void>(
      `/api/spaces/${spaceId}/branches/${branchId}/domains/${encodeURIComponent(name)}/datasets/${encodeURIComponent(dataset)}`,
      { method: 'DELETE' },
    ),
  saveManualDataset: (
    spaceId: string,
    branchId: string,
    name: string,
    current: string | null,
    body: ManualDatasetBody,
  ) =>
    apiFetch<{ dataset: DomainDataset; impacts: DomainImpact[] }>(
      `/api/spaces/${spaceId}/branches/${branchId}/domains/${encodeURIComponent(name)}/datasets${
        current === null ? '' : `/${encodeURIComponent(current)}`
      }`,
      { method: current === null ? 'POST' : 'PUT', body: JSON.stringify(body) },
    ),
  /** Renommer un dataset dérivé (ticket a35376b9 ; un manuel passe par `saveManualDataset`) : le corps ne porte que le nom,
   * le serveur fait suivre les liens et répond 409 `dataset_change_impacts` sans `confirm`. */
  renameDomainDataset: (
    spaceId: string,
    branchId: string,
    name: string,
    dataset: string,
    body: { name: string; confirm: boolean },
  ) =>
    apiFetch<{ dataset: DomainDataset; impacts: DomainImpact[] }>(
      `/api/spaces/${spaceId}/branches/${branchId}/domains/${encodeURIComponent(name)}/datasets/${encodeURIComponent(dataset)}`,
      { method: 'PUT', body: JSON.stringify(body) },
    ),
  /** Lier des champs d'un dataset manuel (ticket 80bb56af), mêmes règles que pour un asset. */
  linkDomainField: (
    spaceId: string,
    branchId: string,
    name: string,
    dataset: string,
    body: { referentiel: string; links: Record<string, string>; replace: string | null },
  ) =>
    apiFetch<{ ok: boolean; fields: string[] }>(
      `/api/spaces/${spaceId}/branches/${branchId}/domains/${encodeURIComponent(name)}/datasets/${encodeURIComponent(dataset)}/referentiel-link`,
      { method: 'PUT', body: JSON.stringify(body) },
    ),
  unlinkDomainField: (spaceId: string, branchId: string, name: string, dataset: string, field: string) =>
    apiFetch<{ ok: boolean; fields: string[] }>(
      `/api/spaces/${spaceId}/branches/${branchId}/domains/${encodeURIComponent(name)}/datasets/${encodeURIComponent(dataset)}/referentiel-link?field=${encodeURIComponent(field)}`,
      { method: 'DELETE' },
    ),
  previewDomainAssets: (spaceId: string, branchId: string, name: string, body: DomainAddBody) =>
    apiFetch<DomainPlan>(
      `/api/spaces/${spaceId}/branches/${branchId}/domains/${encodeURIComponent(name)}/preview`,
      { method: 'POST', body: JSON.stringify(body) },
    ),
  addDomainAssets: (spaceId: string, branchId: string, name: string, body: DomainAddBody) =>
    apiFetch<DomainPlan & { commit: string | null }>(
      `/api/spaces/${spaceId}/branches/${branchId}/domains/${encodeURIComponent(name)}/assets`,
      { method: 'POST', body: JSON.stringify(body) },
    ),
  listAudit: (params: Record<string, string>) =>
    apiFetch<AuditPage>(`/api/audit?${new URLSearchParams(params).toString()}`),
  listCodePlugins: () =>
    apiFetch<{ plugins: { id: string; label: string; globs: string[] }[] }>(
      '/api/parsing/code-plugins',
    ),
  listCompanionJournal: (f: CompanionJournalFilter, offset: number) =>
    apiFetch<{ turns: CompanionJournalTurn[]; total: number }>(
      `/api/companion-journal${journalQuery(f, { limit: '50', offset: String(offset) })}`,
    ),
  getCompanionJournalTurn: (turnId: string) =>
    apiFetch<{
      turn_id: string
      email: string
      account_deleted: boolean
      companion_id: string
      events: CompanionJournalEvent[]
    }>(
      `/api/companion-journal/${encodeURIComponent(turnId)}`,
    ),
  exportCompanionJournal: (f: CompanionJournalFilter) =>
    apiFetch<{ turns: unknown[] }>(`/api/companion-journal/export${journalQuery(f)}`),
  listParsingPlugins: () => apiFetch<{ plugins: ParsingPlugin[] }>('/api/parsing/plugins'),
  // Profils de parsing (Gael, 08/12/2026) : une source Git en choisit un et le suit.
  listParsingProfiles: () => apiFetch<{ profiles: ParsingProfile[] }>('/api/parsing/profiles'),
  createParsingProfile: (body: ParsingProfile) =>
    apiFetch<ParsingProfile>('/api/parsing/profiles', { method: 'POST', body: JSON.stringify(body) }),
  updateParsingProfile: (slug: string, body: { label: string; parsers: string[] }) =>
    apiFetch<ParsingProfile>(`/api/parsing/profiles/${encodeURIComponent(slug)}`, {
      method: 'PUT',
      body: JSON.stringify(body),
    }),
  deleteParsingProfile: (slug: string) =>
    apiFetch<void>(`/api/parsing/profiles/${encodeURIComponent(slug)}`, { method: 'DELETE' }),
  listSettings: () => apiFetch<{ settings: AppSetting[] }>('/api/settings'),
  getPublicUrl: () => apiFetch<PublicUrlState>('/api/public-url'),
  /** Nom de l'application (Réglages › Paramètres, 10/12/2026) ; vide : le nom par défaut.
   * Lu sans session : la barre de l'écran de connexion le porte aussi. */
  getAppTitle: () => apiFetch<{ title: string }>('/api/app-title'),
  saveAppTitle: (title: string) =>
    apiFetch<{ title: string }>('/api/app-title', { method: 'PUT', body: JSON.stringify({ title }) }),
  savePublicUrl: (publicUrl: string) =>
    apiFetch<PublicUrlState>('/api/public-url', { method: 'PUT', body: JSON.stringify({ public_url: publicUrl }) }),
  /** Adresses internes admises des imports par API (ticket 5172f09c) : noms d'hôte,
   * adresses IP ou plages d'un réseau privé ; vide, adresses publiques seulement. */
  getImportApiHosts: () => apiFetch<{ hosts: string[] }>('/api/import-api-hosts'),
  saveImportApiHosts: (hosts: string[]) =>
    apiFetch<{ hosts: string[] }>('/api/import-api-hosts', { method: 'PUT', body: JSON.stringify({ hosts }) }),
  setSetting: (key: string, value: number) =>
    apiFetch<AppSetting>(`/api/settings/${encodeURIComponent(key)}`, {
      method: 'PUT',
      body: JSON.stringify({ value }),
    }),
  resetSetting: (key: string) =>
    apiFetch<AppSetting>(`/api/settings/${encodeURIComponent(key)}`, { method: 'DELETE' }),
  setPluginParam: (pluginId: string, slug: string, value: string) =>
    apiFetch<{ plugin_id: string; slug: string; value: string }>(
      `/api/parsing/plugins/${encodeURIComponent(pluginId)}/parameters/${encodeURIComponent(slug)}`,
      { method: 'PUT', body: JSON.stringify({ value }) },
    ),
  draftMerge: (spaceId: string, branchId: string, path: string) =>
    apiFetch<MergeView>(
      `/api/spaces/${spaceId}/branches/${branchId}/draft/merge?path=${encodeURIComponent(path)}`,
    ),
  resolveMerge: (
    spaceId: string,
    branchId: string,
    body: { path: string; resolutions?: Record<string, MergeChoice>; delete?: boolean; content?: string },
  ) =>
    apiFetch<{ path: string; merged: boolean }>(`/api/spaces/${spaceId}/branches/${branchId}/draft/merge`, {
      method: 'POST',
      body: JSON.stringify(body),
    }),
  automerge: (spaceId: string, branchId: string) =>
    apiFetch<{ merged: string[]; conflicts: string[] }>(
      `/api/spaces/${spaceId}/branches/${branchId}/draft/automerge`,
      { method: 'POST' },
    ),
  draftImpacts: (spaceId: string, branchId: string) =>
    apiFetch<{ impacts: ImpactItem[]; pending: number }>(
      `/api/spaces/${spaceId}/branches/${branchId}/draft/impacts`,
    ),
  verifyImpact: (spaceId: string, branchId: string, path: string) =>
    apiFetch<{ path: string; verified: boolean }>(
      `/api/spaces/${spaceId}/branches/${branchId}/draft/impacts/verify`,
      { method: 'POST', body: JSON.stringify({ path }) },
    ),
  publicationState: (
    spaceId: string,
    branchId: string,
    params: { filter: PublicationFilter; q?: string; limit?: number },
  ) => {
    const query = new URLSearchParams({ filter: params.filter })
    if (params.q) query.set('q', params.q)
    if (params.limit !== undefined) query.set('limit', String(params.limit))
    return apiFetch<PublicationState>(
      `/api/spaces/${spaceId}/branches/${branchId}/draft/validation/state?${query.toString()}`,
    )
  },
  requestValidationPass: (spaceId: string, branchId: string) =>
    apiFetch<{ queued: boolean }>(`/api/spaces/${spaceId}/branches/${branchId}/draft/validation/passes`, {
      method: 'POST',
    }),
  publishReadiness: (spaceId: string, branchId: string) =>
    apiFetch<PublishReadiness>(`/api/spaces/${spaceId}/branches/${branchId}/draft/readiness`),
  publishDraft: (spaceId: string, branchId: string, comment: string) =>
    apiFetch<PublishResult>(`/api/spaces/${spaceId}/branches/${branchId}/draft/publish`, {
      method: 'POST',
      body: JSON.stringify({ comment }),
    }),
  publishProgress: (spaceId: string, branchId: string) =>
    apiFetch<PublishProgress>(`/api/spaces/${spaceId}/branches/${branchId}/draft/publish/progress`),
  shelveDraft: (spaceId: string, branchId: string) =>
    apiFetch<{ shelved: number; shelf: { count: number; updated_at: string } | null }>(
      `/api/spaces/${spaceId}/branches/${branchId}/draft/shelve`,
      { method: 'POST' },
    ),
  recallShelf: (spaceId: string, branchId: string) =>
    apiFetch<RecallResult>(`/api/spaces/${spaceId}/branches/${branchId}/draft/recall`, { method: 'POST' }),
  publicationQueue: (spaceId: string, branchId: string) =>
    apiFetch<PublicationQueueState>(`/api/spaces/${spaceId}/branches/${branchId}/draft/publications`),
  startReview: (spaceId: string, branchId: string, publicationId: string) =>
    apiFetch<PublicationQueueState>(
      `/api/spaces/${spaceId}/branches/${branchId}/draft/publications/${publicationId}/review`,
      { method: 'POST' },
    ),
  reviewHeartbeat: (spaceId: string, branchId: string) =>
    apiFetch<{ ok: boolean }>(`/api/spaces/${spaceId}/branches/${branchId}/draft/publications/review/heartbeat`, {
      method: 'POST',
    }),
  releaseReview: (spaceId: string, branchId: string) =>
    apiFetch<{ ok: boolean }>(`/api/spaces/${spaceId}/branches/${branchId}/draft/publications/review/release`, {
      method: 'POST',
    }),
  reviewDiff: (spaceId: string, branchId: string, path: string) =>
    apiFetch<{ path: string; base: string | null; mine: string | null }>(
      `/api/spaces/${spaceId}/branches/${branchId}/draft/publications/review/diff?path=${encodeURIComponent(path)}`,
    ),
  commitReview: (spaceId: string, branchId: string) =>
    apiFetch<{ corrected: number }>(`/api/spaces/${spaceId}/branches/${branchId}/draft/publications/review/commit`, {
      method: 'POST',
    }),
  acceptReview: (spaceId: string, branchId: string) =>
    apiFetch<{ publication: PendingPublication }>(
      `/api/spaces/${spaceId}/branches/${branchId}/draft/publications/review/accept`,
      { method: 'POST' },
    ),
  refuseReview: (spaceId: string, branchId: string, comment: string) =>
    apiFetch<{ publication: PendingPublication }>(
      `/api/spaces/${spaceId}/branches/${branchId}/draft/publications/review/refuse`,
      { method: 'POST', body: JSON.stringify({ comment }) },
    ),
  // Annuler des modifications de son brouillon (ticket 0016cb80) : les objets choisis
  // redeviennent la version publiée ; `created_lost` : ceux créés dans le brouillon, perdus.
  revertDraft: (spaceId: string, branchId: string, body: { paths?: string[]; prefixes?: string[]; all?: boolean }) =>
    apiFetch<{ reverted: string[]; created_lost: string[] }>(
      `/api/spaces/${spaceId}/branches/${branchId}/draft/revert`,
      { method: 'POST', body: JSON.stringify(body) },
    ),
  /** « Fusionner maintenant » : la fusion de ma publication en attente est reproposée à la forge. */
  mergePublication: (spaceId: string, branchId: string) =>
    apiFetch<{ result: 'merged' | 'refused'; reason?: string }>(
      `/api/spaces/${spaceId}/branches/${branchId}/draft/publication/merge`,
      { method: 'POST' },
    ),
  withdrawPublication: (spaceId: string, branchId: string) =>
    apiFetch<{ publication: PendingPublication }>(
      `/api/spaces/${spaceId}/branches/${branchId}/draft/publication/withdraw`,
      { method: 'POST' },
    ),
  branchHead: (spaceId: string, branchId: string) =>
    apiFetch<{ sha: string }>(`/api/spaces/${spaceId}/branches/${branchId}/head`),
  listDraftChanges: (spaceId: string, branchId: string) =>
    apiFetch<DraftChanges>(`/api/spaces/${spaceId}/branches/${branchId}/raw-explorer/changes`),
  myDraft: (spaceId: string, branchId: string) =>
    apiFetch<DraftSummary>(`/api/spaces/${spaceId}/branches/${branchId}/draft`).then((draft) => {
      resetDraftViewWhenEmpty(branchId, draft.count)
      return draft
    }),
  /** Les noms des fichiers de mon brouillon, par chemin (page Publier). */
  draftLabels: (spaceId: string, branchId: string) =>
    apiFetch<{ labels: Record<string, FileLabel> }>(`/api/spaces/${spaceId}/branches/${branchId}/draft/labels`),
  /** Enregistre le commentaire du commit, gardé avec le brouillon (404 draft_empty sans brouillon). */
  setCommitMessage: (spaceId: string, branchId: string, message: string) =>
    apiFetch<{ commit_message: string }>(`/api/spaces/${spaceId}/branches/${branchId}/draft/commit-message`, {
      method: 'PUT',
      body: JSON.stringify({ message }),
    }),
  /** Sauvegarde de mon brouillon en zip : un lien de téléchargement, comme un fichier. */
  draftArchiveUrl: (spaceId: string, branchId: string) =>
    `/api/spaces/${spaceId}/branches/${branchId}/draft/archive`,
  restoreDraftArchive: (spaceId: string, branchId: string, file: File) => {
    const form = new FormData()
    form.append('file', file)
    return apiUpload<RestoreResult>(`/api/spaces/${spaceId}/branches/${branchId}/draft/archive`, form, 'POST')
  },
  listVersions: (spaceId: string, branchId: string) =>
    apiFetch<{
      versions: { number: number; label: string; commit: string; author: string; date: string }[]
    }>(`/api/spaces/${spaceId}/branches/${branchId}/versions`),
  createVersion: (spaceId: string, branchId: string, label: string) =>
    apiFetch<{ number: number; commit: string; already_exists: boolean }>(
      `/api/spaces/${spaceId}/branches/${branchId}/versions`,
      { method: 'POST', body: JSON.stringify({ label }) },
    ),
  /** `createdLost` : fichiers créés au brouillon dont la perte est confirmée (ticket
   * 35c565de) ; s'il en manque, refus 409 `version_restore_created_lost` avec la liste. */
  restoreVersion: (spaceId: string, branchId: string, number: number, createdLost: string[] = []) =>
    apiFetch<{ number: number; label: string; already_current: boolean; created: boolean; created_lost: string[] }>(
      `/api/spaces/${spaceId}/branches/${branchId}/versions/${number}/restore`,
      { method: 'POST', body: JSON.stringify({ created_lost: createdLost }) },
    ),
  /** `branchId` : la branche que montre l'écran, dont les commits non publiés sont
   * dessinés (ticket 37b89b0f) ; sans elle, la branche regardée enregistrée. */
  getRailmap: (spaceId: string, limit: number, branchId?: string | null) =>
    apiFetch<RailMapData>(`/api/spaces/${spaceId}/railmap?limit=${limit}${branchParam('&', branchId)}`),
  getMermaidTheme: () => apiFetch<ExportTheme>('/api/settings/export-theme/mermaid'),
  /** Une sauvegarde de l'instance tourne-t-elle ? (ticket 4bd30611) */
  backupStatus: () => apiFetch<{ running: boolean }>(`${BACKUP_URL}/status`),
  restoreUpload,
  /** Avec le jeton, l'état se lit sans session : la restauration les révoque toutes. */
  restoreStatus: (token?: string) =>
    apiFetch<RestoreStatus>(`${RESTORE_URL}/status`, token ? { headers: { 'X-Restore-Token': token } } : undefined),
  restoreStart: (token: string, confirmation: string) =>
    apiFetch<RestoreStatus>(`${RESTORE_URL}/start`, {
      method: 'POST',
      body: JSON.stringify({ token, confirmation }),
    }),
  restoreDiscard: () => apiFetch<void>(RESTORE_URL, { method: 'DELETE' }),
  setMermaidTheme: (colors: Record<string, string>) =>
    apiFetch<ExportTheme>('/api/settings/export-theme/mermaid', { method: 'PUT', body: JSON.stringify({ colors }) }),
  resetMermaidTheme: () => apiFetch<ExportTheme>('/api/settings/export-theme/mermaid', { method: 'DELETE' }),
  listColorStyles: () => apiFetch<{ styles: ManagedColorStyle[] }>('/api/settings/color-styles'),
  createColorStyle: (body: ColorStyleBody) =>
    apiFetch<ColorStyle>('/api/settings/color-styles', { method: 'POST', body: JSON.stringify(body) }),
  updateColorStyle: (id: string, body: ColorStyleBody) =>
    apiFetch<ColorStyle>(`/api/settings/color-styles/${id}`, { method: 'PUT', body: JSON.stringify(body) }),
  deleteColorStyle: (id: string) => apiFetch<void>(`/api/settings/color-styles/${id}`, { method: 'DELETE' }),
  /** Le style d'un espace : demande de l'administrer. */
  getSpaceColorStyle: (spaceId: string) => apiFetch<SpaceColorStyle>(`/api/spaces/${spaceId}/color-style`),
  setSpaceColorStyle: (spaceId: string, styleId: string | null) =>
    apiFetch<SpaceColorStyle>(`/api/spaces/${spaceId}/color-style`, {
      method: 'PUT',
      body: JSON.stringify({ style_id: styleId }),
    }),
  getCommit: (spaceId: string, sha: string, branchId?: string | null) =>
    apiFetch<CommitDetails>(`/api/spaces/${spaceId}/commits/${encodeURIComponent(sha)}${branchParam('?', branchId)}`),
  /** L'accès au dépôt (ticket fd8c350e) : une connexion personnelle (`connection_id`, copiée
   * dans l'espace) OU un jeton saisi (`forge`, `url`, `token`). */
  createSpace: (body: {
    name: string
    slug: string
    repo_url: string
    connection_id?: string
    forge?: string
    url?: string
    token?: string
  }) =>
    apiFetch<GitSpace & { probe: unknown }>('/api/spaces', {
      method: 'POST',
      body: JSON.stringify(body),
    }),
  /** Un droit en échec est une réponse 200 `ok: false` qui dit lequel et pourquoi. */
  probeSpace: (id: string) =>
    apiFetch<{ ok: boolean; failed_right?: string; cause?: string; residuals?: string[] }>(
      `/api/spaces/${id}/probe`,
      { method: 'POST' },
    ),
  deleteSpace: (id: string) => apiFetch(`/api/spaces/${id}`, { method: 'DELETE' }),

  listGovernedTags: () =>
    apiFetch<{ tags: GovernedTag[]; unmanaged?: { id: string; assets: number }[] }>('/api/governance/tags'),
  // Les assets qui portent chaque tag, dans la vue (ticket db130ab5).
  governedTagUsages: () => apiFetch<{ usages: Record<string, TaggedAsset[]> }>('/api/governance/tags/usages'),
  createGovernedTag: (body: GovernedTagInput) =>
    apiFetch<GovernedTag>('/api/governance/tags', { method: 'POST', body: JSON.stringify(body) }),
  updateGovernedTag: (id: string, body: GovernedTagInput) =>
    apiFetch<GovernedTag>(`/api/governance/tags/${id}`, {
      method: 'PUT',
      body: JSON.stringify(body),
    }),
  deleteGovernedTag: (id: string) =>
    apiFetch(`/api/governance/tags/${id}`, { method: 'DELETE' }),
  removeFieldClass: (body: ClassificationRemoval) =>
    apiFetch('/api/governance/classification-removals', { method: 'POST', body: JSON.stringify(body) }),
  restoreFieldClass: (body: ClassificationRemoval) =>
    apiFetch('/api/governance/classification-removals/restore', {
      method: 'POST',
      body: JSON.stringify(body),
    }),
  removeObjectTag: (body: { object: string; tag: string; title: string }) =>
    apiFetch('/api/governance/tag-removals', { method: 'POST', body: JSON.stringify(body) }),
  restoreObjectTag: (body: { object: string; tag: string; title: string }) =>
    apiFetch('/api/governance/tag-removals/restore', {
      method: 'POST',
      body: JSON.stringify(body),
    }),
  listRelationProfiles: () =>
    apiFetch<{ profiles: RelationProfileFile[] }>('/api/governance/relation-profiles'),
  saveRelationProfile: (id: string, body: RelationProfileInput, options?: SaveOptions) =>
    apiFetch<RelationProfileFile>(`/api/governance/relation-profiles/${id}${createFlag(options)}`, {
      method: 'PUT',
      body: JSON.stringify(body),
    }),
  deleteRelationProfile: (id: string) =>
    apiFetch(`/api/governance/relation-profiles/${id}`, { method: 'DELETE' }),
  previewRelationProfile: (spaceId: string, branchId: string, source: string, body: RelationProfileInput) =>
    apiFetch<RelationPreview>(
      `/api/spaces/${spaceId}/branches/${branchId}/raw-explorer/relation-profiles/preview?source=${encodeURIComponent(source)}`,
      { method: 'POST', body: JSON.stringify(body) },
    ),
  listTagRules: () => apiFetch<{ rules: TagRuleFile[] }>('/api/governance/tag-rules'),
  saveTagRule: (id: string, body: TagRuleInput, options?: SaveOptions) =>
    apiFetch<TagRuleFile & { created_tags: string[] }>(`/api/governance/tag-rules/${id}${createFlag(options)}`, {
      method: 'PUT',
      body: JSON.stringify(body),
    }),
  setBuiltinTagRuleState: (id: string, enabled: boolean) =>
    apiFetch<TagRuleFile & { created_tags: string[] }>(`/api/governance/tag-rules/${id}/state`, {
      method: 'PUT',
      body: JSON.stringify({ enabled }),
    }),
  deleteTagRule: (id: string) => apiFetch(`/api/governance/tag-rules/${id}`, { method: 'DELETE' }),
  listClassificationRules: () =>
    apiFetch<{ rules: ClassificationRuleFile[] }>('/api/governance/classification-rules'),
  saveClassificationRule: (id: string, body: ClassificationRuleInput, options?: SaveOptions) =>
    apiFetch<ClassificationRuleFile>(`/api/governance/classification-rules/${id}${createFlag(options)}`, {
      method: 'PUT',
      body: JSON.stringify(body),
    }),
  setBuiltinClassificationRuleState: (id: string, enabled: boolean) =>
    apiFetch<ClassificationRuleFile>(`/api/governance/classification-rules/${id}/state`, {
      method: 'PUT',
      body: JSON.stringify({ enabled }),
    }),
  deleteClassificationRule: (id: string) =>
    apiFetch(`/api/governance/classification-rules/${id}`, { method: 'DELETE' }),
  classificationRulesUsage: (spaceId: string, branchId: string) =>
    apiFetch<{ rules: Record<string, number> }>(
      `/api/spaces/${spaceId}/branches/${branchId}/raw-explorer/classification-rules/usage`,
    ),
  classificationRuleFields: (spaceId: string, branchId: string, ruleId: string) =>
    apiFetch<{ objects: ClassifiedObject[] }>(
      `/api/spaces/${spaceId}/branches/${branchId}/raw-explorer/classification-rules/${ruleId}/fields`,
    ),
  previewClassificationRule: (spaceId: string, branchId: string, body: ClassificationRuleInput) =>
    apiFetch<{ fields: number; object_count: number; objects: ClassifiedObject[] }>(
      `/api/spaces/${spaceId}/branches/${branchId}/raw-explorer/classification-rules/preview`,
      { method: 'POST', body: JSON.stringify(body) },
    ),
  tagRulesUsage: (spaceId: string, branchId: string) =>
    apiFetch<{ rules: Record<string, TagRuleHits> }>(
      `/api/spaces/${spaceId}/branches/${branchId}/raw-explorer/tag-rules/usage`,
    ),
  previewTagRule: (spaceId: string, branchId: string, body: TagRuleInput) =>
    apiFetch<TagRuleHits>(
      `/api/spaces/${spaceId}/branches/${branchId}/raw-explorer/tag-rules/preview`,
      { method: 'POST', body: JSON.stringify(body) },
    ),
  exportGovernedTags: () => apiFetch<{ yaml: string }>('/api/governance/tags/export'),
  importGovernedTags: (yaml: string) =>
    apiFetch<{ imported: number }>('/api/governance/tags/import', {
      method: 'POST',
      body: JSON.stringify({ yaml }),
    }),

  listCertifications: () =>
    apiFetch<{ certifications: Certification[] }>('/api/governance/certifications'),
  createCertification: (body: CertificationInput) =>
    apiFetch<Certification>('/api/governance/certifications', {
      method: 'POST',
      body: JSON.stringify(body),
    }),
  updateCertification: (id: string, body: CertificationInput) =>
    apiFetch<Certification>(`/api/governance/certifications/${id}`, {
      method: 'PUT',
      body: JSON.stringify(body),
    }),
  deleteCertification: (id: string) =>
    apiFetch(`/api/governance/certifications/${id}`, { method: 'DELETE' }),
  createCertificationPresets: () =>
    apiFetch<{ certifications: Certification[] }>('/api/governance/certifications/presets', {
      method: 'POST',
    }),

  listSchemes: () =>
    apiFetch<{ schemes: ClassificationScheme[] }>('/api/governance/classifications'),
  createScheme: (body: SchemeInput) =>
    apiFetch<ClassificationScheme>('/api/governance/classifications', {
      method: 'POST',
      body: JSON.stringify(body),
    }),
  updateScheme: (id: string, body: Omit<SchemeInput, 'id' | 'levels'> & { display_order: number }) =>
    apiFetch<ClassificationScheme>(`/api/governance/classifications/${id}`, {
      method: 'PUT',
      body: JSON.stringify(body),
    }),
  deleteScheme: (id: string) =>
    apiFetch(`/api/governance/classifications/${id}`, { method: 'DELETE' }),
  addLevel: (schemeId: string, body: LevelInput) =>
    apiFetch<ClassificationLevel>(`/api/governance/classifications/${schemeId}/levels`, {
      method: 'POST',
      body: JSON.stringify(body),
    }),
  // `confirmBuiltinRules` : la personne a vu les règles fournies par Ossie qui cesseront
  // de classer après le renommage (décision de Gael, ticket 3f9c7583).
  updateLevel: (schemeId: string, levelId: string, body: LevelInput, confirmBuiltinRules = false) =>
    apiFetch<ClassificationLevel>(
      `/api/governance/classifications/${schemeId}/levels/${levelId}${confirmBuiltinRules ? '?confirm_builtin_rules=true' : ''}`,
      { method: 'PUT', body: JSON.stringify(body) },
    ),
  deleteLevel: (schemeId: string, levelId: string) =>
    apiFetch(`/api/governance/classifications/${schemeId}/levels/${levelId}`, { method: 'DELETE' }),
  reorderLevels: (schemeId: string, order: string[]) =>
    apiFetch(`/api/governance/classifications/${schemeId}/levels`, {
      method: 'PUT',
      body: JSON.stringify({ order }),
    }),
  exportScheme: (id: string) =>
    apiFetch<{ yaml: string }>(`/api/governance/classifications/${id}/export`),
  importScheme: (yaml: string) =>
    apiFetch<ClassificationScheme>('/api/governance/classifications/import', {
      method: 'POST',
      body: JSON.stringify({ yaml }),
    }),

  listProfiles: () =>
    apiFetch<{ profiles: ProfileItem[]; catalog: CapabilityDomain[] }>('/api/profiles'),
  /** Les types proposés par la grille des droits par type (ticket e33f145d). */
  listProfileKinds: () =>
    apiFetch<{ genres: (KindGenre & { kinds: KindRow[] })[] }>('/api/profiles/kinds'),
  /** Les droits par genre de la personne connectée sur un espace (ticket e33f145d). */
  getKindRights: (spaceId: string) => apiFetch<KindRightsState>(`/api/spaces/${spaceId}/kind-rights`),
  createProfile: (body: {
    name: string
    slug: string
    description: string
    capabilities: string[]
    kind_rights?: Record<string, string[]>
  }) =>
    apiFetch<ProfileItem>('/api/profiles', { method: 'POST', body: JSON.stringify(body) }),
  updateProfile: (
    id: string,
    body: {
      name: string
      slug?: string
      description: string
      capabilities: string[]
      kind_rights?: Record<string, string[]>
    },
  ) =>
    apiFetch<ProfileItem>(`/api/profiles/${id}`, { method: 'PUT', body: JSON.stringify(body) }),
  duplicateProfile: (id: string) =>
    apiFetch<ProfileItem>(`/api/profiles/${id}/duplicate`, { method: 'POST' }),
  setDefaultProfile: (id: string) =>
    apiFetch<ProfileItem>(`/api/profiles/${id}/default`, { method: 'POST' }),
  deleteProfile: (id: string) => apiFetch(`/api/profiles/${id}`, { method: 'DELETE' }),

  searchUsers: (q: string, profileId: string, teamId: string, limit: number, offset: number) => {
    const p = new URLSearchParams({
      q,
      profile_id: profileId,
      team_id: teamId,
      limit: String(limit),
      offset: String(offset),
    })
    return apiFetch<{ users: UserItem[]; total: number }>(`/api/users?${p.toString()}`)
  },
  assignUserProfile: (userId: string, profileId: string) =>
    apiFetch<{ ok: boolean }>(`/api/users/${userId}/profile`, {
      method: 'PUT',
      body: JSON.stringify({ profile_id: profileId }),
    }),
  listTeams: () => apiFetch<{ teams: TeamItem[] }>('/api/teams'),
  // Nom déjà pris : 409 `team_name_taken` (page Équipes) ; `reuseExisting` (page
  // Utilisateurs) rend l'équipe existante, `created: false` (décision de Gael, ticket acf2b3cc).
  createTeam: (name: string, slug = '', reuseExisting = false) =>
    apiFetch<{ id: string; name: string; slug: string; origin: string; created: boolean }>(
      '/api/teams',
      {
        method: 'POST',
        body: JSON.stringify({ name, slug, reuse_existing: reuseExisting }),
      },
    ),
  renameTeam: (teamId: string, name: string) =>
    apiFetch<{ ok: boolean }>(`/api/teams/${teamId}`, {
      method: 'PUT',
      body: JSON.stringify({ name }),
    }),
  deleteTeam: (teamId: string) =>
    apiFetch<{ ok: boolean }>(`/api/teams/${teamId}`, { method: 'DELETE' }),
  setTeamProfile: (teamId: string, profileId: string | null) =>
    apiFetch<{ ok: boolean }>(`/api/teams/${teamId}/profile`, {
      method: 'PUT',
      body: JSON.stringify({ profile_id: profileId }),
    }),
  addUserTeam: (userId: string, teamId: string) =>
    apiFetch<{ ok: boolean }>(`/api/users/${userId}/teams`, {
      method: 'POST',
      body: JSON.stringify({ team_id: teamId }),
    }),
  removeUserTeam: (userId: string, teamId: string) =>
    apiFetch<{ ok: boolean; removed: boolean }>(`/api/users/${userId}/teams/${teamId}`, {
      method: 'DELETE',
    }),

  listConnectors: () =>
    apiFetch<{
      connectors: OidcConnectorItem[]
      default_scopes: string
      pinned_count: number
      callback_url: string
    }>('/api/oidc/connectors'),
  connectorsDiscovery: () =>
    apiFetch<Record<string, string>>('/api/oidc/connectors/discovery'),
  checkDiscovery: (issuer: string) =>
    apiFetch<{ ok: boolean }>('/api/oidc/connectors/check-discovery', {
      method: 'POST',
      body: JSON.stringify({ issuer }),
    }),
  setRolesClaim: (connectorId: string, rolesClaim: string) =>
    apiFetch(`/api/oidc/connectors/${connectorId}/roles-claim`, {
      method: 'PUT',
      body: JSON.stringify({ roles_claim: rolesClaim }),
    }),
  setLoginRouting: (connectorId: string, emailDomains: string, loginPrompt: string) =>
    apiFetch<{ email_domains: string[]; login_prompt: string }>(
      `/api/oidc/connectors/${connectorId}/login-routing`,
      { method: 'PUT', body: JSON.stringify({ email_domains: emailDomains, login_prompt: loginPrompt }) },
    ),
  setTeamClaim: (connectorId: string, teamClaim: string) =>
    apiFetch(`/api/oidc/connectors/${connectorId}/team-claim`, {
      method: 'PUT',
      body: JSON.stringify({ team_claim: teamClaim }),
    }),
  addRoleMapping: (connectorId: string, roleValue: string, profileId: string) =>
    apiFetch(`/api/oidc/connectors/${connectorId}/mappings`, {
      method: 'POST',
      body: JSON.stringify({ role_value: roleValue, profile_id: profileId }),
    }),
  deleteRoleMapping: (connectorId: string, mappingId: string) =>
    apiFetch(`/api/oidc/connectors/${connectorId}/mappings/${mappingId}`, { method: 'DELETE' }),
  reorderRoleMappings: (connectorId: string, order: string[]) =>
    apiFetch(`/api/oidc/connectors/${connectorId}/mappings`, {
      method: 'PUT',
      body: JSON.stringify({ order }),
    }),
  removeUserPin: (userId: string) =>
    apiFetch(`/api/users/${userId}/pin`, { method: 'DELETE' }),
  userDeparture: (userId: string, successorId: string) =>
    apiFetch<UserDeparture>(
      `/api/users/${userId}/departure?${new URLSearchParams({ successor_id: successorId }).toString()}`,
    ),
  setUserDisabled: (userId: string, disabled: boolean) =>
    apiFetch<{ disabled: boolean }>(`/api/users/${userId}/disabled`, {
      method: 'PUT',
      body: JSON.stringify({ disabled }),
    }),
  deleteUserAccount: (userId: string, body: AccountDeletion) =>
    apiFetch<{ ok: boolean }>(`/api/users/${userId}/deletion`, { method: 'POST', body: JSON.stringify(body) }),
  createConnector: (body: {
    label: string
    slug: string
    issuer: string
    client_id: string
    client_secret_slug: string
    scopes: string
  }) => apiFetch('/api/oidc/connectors', { method: 'POST', body: JSON.stringify(body) }),
  deleteConnector: (id: string, deleteSecret = false) =>
    apiFetch(`/api/oidc/connectors/${id}?delete_secret=${deleteSecret}`, { method: 'DELETE' }),
  listApiKeys: () => apiFetch<{ keys: ApiKeyItem[] }>('/api/api-keys'),
  apiKeyOptions: () => apiFetch<ApiKeyOptions>('/api/api-keys/options'),
  issueApiKey: (label: string, agentProfileId: string) =>
    apiFetch<{ key: ApiKeyItem; secret: string }>('/api/api-keys', {
      method: 'POST',
      body: JSON.stringify({ label, agent_profile_id: agentProfileId }),
    }),
  changeApiKeyProfile: (id: string, agentProfileId: string) =>
    apiFetch<ApiKeyItem>(`/api/api-keys/${id}/profile`, {
      method: 'PUT',
      body: JSON.stringify({ agent_profile_id: agentProfileId }),
    }),
  revokeApiKey: (id: string) =>
    apiFetch<ApiKeyItem>(`/api/api-keys/${id}/revoke`, { method: 'POST' }),
  oauthRequest: (id: string) =>
    apiFetch<OAuthConsentRequest>(`/api/oauth/requests/${encodeURIComponent(id)}`),
  approveOAuthRequest: (id: string, agentProfileId: string) =>
    apiFetch<{ redirect_url: string }>(`/api/oauth/requests/${encodeURIComponent(id)}/approve`, {
      method: 'POST',
      body: JSON.stringify({ agent_profile_id: agentProfileId }),
    }),
  denyOAuthRequest: (id: string) =>
    apiFetch<{ redirect_url: string }>(`/api/oauth/requests/${encodeURIComponent(id)}/deny`, {
      method: 'POST',
    }),
  myAgentConnections: () =>
    apiFetch<{ connections: AgentConnection[]; agent_profiles: UsableAgentProfile[] }>(
      '/api/agent-connections',
    ),
  allAgentConnections: () =>
    apiFetch<{ connections: AgentConnection[] }>('/api/agent-connections/all'),
  changeAgentConnectionProfile: (id: string, agentProfileId: string) =>
    apiFetch<AgentConnection>(`/api/agent-connections/${id}/profile`, {
      method: 'PUT',
      body: JSON.stringify({ agent_profile_id: agentProfileId }),
    }),
  revokeAgentConnection: (id: string) =>
    apiFetch<AgentConnection>(`/api/agent-connections/${id}/revoke`, { method: 'POST' }),
  listAgentProfiles: () =>
    apiFetch<{ profiles: AgentProfileItem[]; catalog: PrimitiveSpec[] }>('/api/agent-profiles'),
  createAgentProfile: (body: AgentProfileBody) =>
    apiFetch<AgentProfileItem>('/api/agent-profiles', { method: 'POST', body: JSON.stringify(body) }),
  updateAgentProfile: (id: string, body: AgentProfileBody) =>
    apiFetch<AgentProfileItem>(`/api/agent-profiles/${id}`, { method: 'PUT', body: JSON.stringify(body) }),
  duplicateAgentProfile: (id: string) =>
    apiFetch<AgentProfileItem>(`/api/agent-profiles/${id}/duplicate`, { method: 'POST' }),
  deleteAgentProfile: (id: string) => apiFetch(`/api/agent-profiles/${id}`, { method: 'DELETE' }),
}


// --- Module commun d'import (enabler 4f32c8c6) ---------------------------------------------
// Les écrans d'import (déclaration, fichier d'exemple, template, essai, import)
// ne connaissent pas leur cible : ils reçoivent ces appels, liés à l'adresse des
// imports d'un référentiel ou d'un type de cartographie. Mêmes routes partout
// sous cette adresse.

/** Filtres de l'aperçu d'un import (ticket 32e41ab7) : texte cherché, dans toutes
 * les colonnes ou une seule, et numéros de ligne (« 120 », « 100-150 », « 3, 7 »). */
export interface ImportPreviewFilter {
  q: string
  colonne: string
  lignes: string
}

function previewQuery(filter?: ImportPreviewFilter): string {
  if (!filter) return ''
  const params = new URLSearchParams()
  if (filter.q.trim()) params.set('q', filter.q.trim())
  if (filter.colonne) params.set('colonne', filter.colonne)
  if (filter.lignes.trim()) params.set('lignes', filter.lignes.trim())
  const text = params.toString()
  return text ? `?${text}` : ''
}

export interface ImportsApi {
  /** Adresse des imports de la cible (sert aussi de clé de cache). */
  base: string
  /** La page d'une exécution (éléments gardés car utilisés), dans l'écran de la cible. */
  runPath: (slug: string, runId: number) => string
  /** La fiche d'un élément ou d'une utilisation (`ref`), si la cible en a (la cartographie). */
  itemPath?: (ref: string) => string
  /** Clés de cache que rend périmées un import abouti (ce que la cible affiche). */
  invalidates: string[]
  /** Le catalogue de fonctions de l'éditeur du template, s'il est plus large que celui des
   * imports (cartographie : `sequence`, `object`, `type`, ticket b2dbad17). */
  catalogUrl?: string
  /** `unreadable` (ticket D20a) : les slugs des imports dont la déclaration est illisible. */
  list: () => Promise<{ imports: ReferentielImportSummary[]; unreadable?: string[] }>
  get: (slug: string) => Promise<ReferentielImportDetail>
  create: (body: { label: string; slug: string; format: ImportFormat }) => Promise<ReferentielImportDetail>
  /** « Résoudre le template » d'après le modèle et les colonnes (ticket 0598c41b). */
  resolve: (slug: string, reading?: ImportReading, example?: string) => Promise<{ template: string }>
  /** Réglages devinés sur un fichier d'exemple pas encore enregistré (ticket c7610715). */
  detectExample: (slug: string, file: File) => Promise<ImportReading>
  /** « Ajouter au modèle » une colonne sans propriété (ticket 221d832b). */
  addProperty: (slug: string, column: string) => Promise<{ property: string; type: string; revision: string | null }>
  /** La propriété choisie pour une colonne, "" pour l'ignorer (ticket 47716786). */
  setMapping: (slug: string, mapping: Record<string, string>) => Promise<ReferentielImportDetail>
  rename: (slug: string, label: string) => Promise<ReferentielImportDetail>
  remove: (slug: string) => Promise<void>
  uploadExample: (slug: string, file: File) => Promise<ReferentielImportDetail>
  /** « Nettoyer » : retire le fichier d'exemple (ticket 34fa9248). */
  clearExample: (slug: string) => Promise<ReferentielImportDetail>
  /** Supprime les éléments créés par cet import (ticket e962319e) ; compte rendu d'import. */
  deleteCreated: (slug: string) => Promise<ImportRunResult>
  setReading: (slug: string, reading: ImportReading) => Promise<ReferentielImportDetail>
  /** `example` : le fichier d'exemple en attente, en base64 (ticket c7610715). */
  preview: (slug: string, reading?: ImportReading, filter?: ImportPreviewFilter, example?: string) => Promise<ImportPreview>
  /** L'essai, avec la stratégie de suppression donnée (sinon celle enregistrée).
   * `rest` : « API REST », la requête et le secret affichés (sinon ceux enregistrés). */
  trial: (
    slug: string,
    template: string,
    deletion?: ImportDeletion,
    /** Les réglages de lecture affichés, et le fichier d'exemple en attente s'il y en a un
     * (ticket E7) ; absents : ceux enregistrés. */
    pending?: { example?: string; reading: ImportReading },
    rest?: ImportRest,
    /** Les identifiants de dédoublonnage affichés (ticket 468a71e0) ; absents : les enregistrés. */
    dedup?: ImportDedupIdentifier[],
    /** Les relations forcées (ticket 976a3dc3), par leur clé ; absentes : aucune. */
    force?: string[],
  ) => Promise<ImportTrial>
  /** `review` : les lignes taguées ont été vues, celles de `refuse` ne sont pas écrites. */
  /** `shown` : le contenu affiché, non enregistré, à appliquer à cet import seulement
   * (ticket c8cdafe4) ; absent : ce qui est enregistré. */
  run: (slug: string, file?: File, review?: ImportReview, shown?: ImportShown) => Promise<ImportRunResult>
  setDeletion: (slug: string, deletion: ImportDeletion) => Promise<ReferentielImportDetail>
  getRun: (slug: string, runId: number) => Promise<ImportRun>
  saveTemplate: (slug: string, template: string) => Promise<ReferentielImportDetail>
  /** Le compte rendu des erreurs en CSV (ticket 941de5c4) : le template donné (sinon
   * l'enregistré), le fichier donné (sinon l'exemple). */
  errorsCsv: (
    slug: string,
    options?: { template?: string; file?: File; rest?: ImportRest; dedup?: ImportDedupIdentifier[]; force?: string[] },
  ) => Promise<Blob>
  /** « API REST » (ticket cca4fc61) : enregistre contrat, opération, requête et secret. */
  setRest: (slug: string, rest: ImportRest) => Promise<ReferentielImportDetail>
  /** « Tester » : l'appel part du serveur (ceux affichés, sinon ceux enregistrés). */
  testRest: (slug: string, rest?: ImportRest) => Promise<ImportRestTest>
  /** « GraphQL » (ticket 28032759) : enregistre contrat, champ de Query, requête et secret. */
  setGraphql: (slug: string, call: ImportRest) => Promise<ReferentielImportDetail>
  /** « Tester » d'un import GraphQL : requête vérifiée, puis l'appel part du serveur. */
  testGraphql: (slug: string, call?: ImportRest) => Promise<ImportRestTest>
  /** Vérifie la requête GraphQL affichée par rapport au contrat, sans appel. */
  checkGraphql: (slug: string, call: ImportRest) => Promise<ImportGraphqlCheck>
  /** Identifiants de dédoublonnage (ticket 468a71e0) : la cartographie seulement ;
   * absent, l'onglet « Dédoublonnage » n'apparaît pas. */
  dedup?: {
    get: (slug: string) => Promise<ImportDedup>
    save: (slug: string, identifiers: ImportDedupIdentifier[]) => Promise<ImportDedup>
  }
  /** « Supprimer » un objet existant cité par une erreur (ticket 468a71e0) : la
   * suppression à la main de la cible, mêmes droits et mêmes refus. */
  deleteItem?: (ref: string) => Promise<unknown>
}

export function importsApi(
  base: string,
  options: { invalidates?: string[]; screen?: string; itemPath?: (ref: string) => string; catalogUrl?: string } = {},
): ImportsApi {
  const one = (slug: string, rest = '') => `${base}/${encodeURIComponent(slug)}${rest}`
  return {
    base,
    itemPath: options.itemPath,
    catalogUrl: options.catalogUrl,
    runPath: (slug, runId) => `${options.screen ?? ''}/imports/${encodeURIComponent(slug)}/executions/${runId}`,
    invalidates: options.invalidates ?? [],
    list: () => apiFetch(base),
    get: (slug) => apiFetch(one(slug)),
    create: (body) => apiFetch(base, { method: 'POST', body: JSON.stringify(body) }),
    rename: (slug, label) => apiFetch(one(slug), { method: 'PATCH', body: JSON.stringify({ label }) }),
    remove: (slug) => apiFetch(one(slug), { method: 'DELETE' }),
    uploadExample: (slug, file) => {
      const form = new FormData()
      form.append('file', file)
      return apiUpload(one(slug, '/exemple'), form)
    },
    clearExample: (slug) => apiFetch(one(slug, '/exemple'), { method: 'DELETE' }),
    deleteCreated: (slug) => apiFetch(one(slug, '/elements-crees'), { method: 'DELETE' }),
    setReading: (slug, reading) => apiFetch(one(slug, '/lecture'), { method: 'PUT', body: JSON.stringify(reading) }),
    preview: (slug, reading, filter, example) =>
      apiFetch(one(slug, '/apercu') + previewQuery(filter), {
        method: 'POST',
        body: reading || example ? JSON.stringify({ ...reading, ...(example ? { example } : {}) }) : undefined,
      }),
    detectExample: (slug, file) => {
      const form = new FormData()
      form.append('file', file)
      // Une lecture : pas de fusion du brouillon avant écriture (comme le CSV).
      return apiDownload(one(slug, '/exemple/detection'), form).then(async (blob) => JSON.parse(await blob.text()) as ImportReading)
    },
    trial: (slug, template, deletion, pending, rest, dedup, force) =>
      apiFetch(one(slug, '/essai'), {
        method: 'POST',
        body: JSON.stringify({
          template,
          deletion,
          ...pending,
          ...(rest ? { rest } : {}),
          ...(dedup ? { dedup } : {}),
          ...(force && force.length > 0 ? { force } : {}),
        }),
      }),
    /** Importer : le fichier donné, ou sans fichier le fichier d'exemple (ticket a909dc66). */
    errorsCsv: (slug, options = {}) => {
      const form = new FormData()
      if (options.template !== undefined) form.append('template', options.template)
      if (options.file) form.append('file', options.file)
      if (options.rest) form.append('rest', JSON.stringify(options.rest))
      if (options.dedup) form.append('dedup', JSON.stringify(options.dedup))
      for (const key of options.force ?? []) form.append('force', key)
      return apiDownload(one(slug, '/erreurs.csv'), form)
    },
    setRest: (slug, rest) => apiFetch(one(slug, '/rest'), { method: 'PUT', body: JSON.stringify(rest) }),
    testRest: (slug, rest) =>
      apiFetch(one(slug, '/rest/tester'), { method: 'POST', body: rest ? JSON.stringify(rest) : undefined }),
    setGraphql: (slug, call) => apiFetch(one(slug, '/graphql'), { method: 'PUT', body: JSON.stringify(call) }),
    testGraphql: (slug, call) =>
      apiFetch(one(slug, '/graphql/tester'), { method: 'POST', body: call ? JSON.stringify(call) : undefined }),
    checkGraphql: (slug, call) =>
      apiFetch(one(slug, '/graphql/verification'), { method: 'POST', body: JSON.stringify(call) }),
    run: (slug, file, review, shown) => {
      const form = new FormData()
      if (file) form.append('file', file)
      if (review) {
        form.append('reviewed', 'true')
        for (const where of review.refuse) form.append('refuse', where)
      }
      if (shown?.template !== undefined) form.append('template', shown.template)
      if (shown?.deletion) form.append('deletion', shown.deletion)
      if (shown?.reading) form.append('reading', JSON.stringify(shown.reading))
      if (shown?.rest) form.append('rest', JSON.stringify(shown.rest))
      if (shown?.dedup) form.append('dedup', JSON.stringify(shown.dedup))
      for (const key of shown?.force ?? []) form.append('force', key)
      return apiUpload(one(slug, '/import'), form, 'POST')
    },
    setDeletion: (slug, deletion) =>
      apiFetch(one(slug, '/suppression'), { method: 'PUT', body: JSON.stringify({ deletion }) }),
    getRun: (slug, runId) => apiFetch(one(slug, `/executions/${runId}`)),
    saveTemplate: (slug, template) => apiFetch(one(slug, '/template'), { method: 'PUT', body: JSON.stringify({ template }) }),
    resolve: (slug, reading, example) =>
      apiFetch(one(slug, '/resoudre'), {
        method: 'POST',
        body: reading || example ? JSON.stringify({ ...reading, ...(example ? { example } : {}) }) : undefined,
      }),
    addProperty: (slug, column) => apiFetch(one(slug, '/proprietes'), { method: 'POST', body: JSON.stringify({ column }) }),
    setMapping: (slug, mapping) =>
      apiFetch(one(slug, '/correspondances'), { method: 'PUT', body: JSON.stringify({ mapping }) }),
  }
}

/** Les imports d'un référentiel (première cible). */
export function referentielImports(spaceId: string, branchId: string, name: string): ImportsApi {
  return importsApi(`/api/spaces/${spaceId}/branches/${branchId}/referentiels/${encodeURIComponent(name)}/imports`, {
    invalidates: ['referentielValues', 'referentiel', 'referentiels'],
    screen: `/referentiels/${encodeURIComponent(name)}`,
  })
}

/** Les imports d'un type de cartographie (ticket 49952be0). */
export function cartoImports(spaceId: string, branchId: string, typeSlug: string): ImportsApi {
  const base = `/api/spaces/${spaceId}/branches/${branchId}/cartographie/types/${encodeURIComponent(typeSlug)}/imports`
  const one = (slug: string) => `${base}/${encodeURIComponent(slug)}/dedoublonnage`
  return {
    ...importsApi(base, {
      invalidates: ['carto-objects', 'carto-types', 'carto-type', 'carto-object'],
      screen: `/cartographie/types/${encodeURIComponent(typeSlug)}`,
      itemPath: (ref) => `/cartographie/objets/${cartoRefPath(ref)}`,
      // Le template d'un import de la cartographie peut calculer la clé (ticket b2dbad17) :
      // l'éditeur propose `sequence`, `object` et `type`, comme pour la règle d'un type.
      catalogUrl: '/api/jslt-functions/identifiants',
    }),
    // Ticket 468a71e0 : identifiants de dédoublonnage, et « Supprimer » dans l'erreur par
    // la route de suppression de la fiche (mêmes droits, mêmes refus : modèle, relation,
    // verrou), plutôt qu'une suppression propre à l'import.
    dedup: {
      get: (slug) => apiFetch(one(slug)),
      save: (slug, identifiers) => apiFetch(one(slug), { method: 'PUT', body: JSON.stringify({ identifiers }) }),
    },
    deleteItem: (ref) => api.deleteCartoObject(spaceId, branchId, ref),
  }
}

// --- Clés personnelles des connexions de modèles (ticket cbcd24b2) ---------------------

/** L'état d'une clé personnelle : aucune ; enregistrée et utilisable ; enregistrée mais
 * la connexion ne permet plus les clés personnelles ; enregistrée pour une adresse que
 * l'administrateur a changée depuis (à ressaisir). */
export type CompanionPersonalKeyState = 'none' | 'active' | 'withdrawn' | 'address_changed'

/** Une connexion de la section : jamais la clé, seulement s'il y en a une. */
export interface CompanionPersonalKeyLine {
  connection_id: string
  label: string
  protocol: string
  base_url: string
  allowed: boolean
  has_key: boolean
  state: CompanionPersonalKeyState
  saved_at: string | null
}

export interface MyCompanionPersonalKeys {
  connections: CompanionPersonalKeyLine[]
  limits: { key: number }
}

export interface CompanionPersonalKeyModel {
  id: string
  display_name: string
}

const COMPANION_KEYS_MINE = '/api/me/companion-keys'

/** Routes des clés personnelles : elles n'agissent que pour moi, et ne prennent jamais
 * l'identifiant d'un utilisateur. */
export const companionKeysApi = {
  mine: () => apiFetch<MyCompanionPersonalKeys>(COMPANION_KEYS_MINE),
  save: (connectionId: string, key: string) =>
    apiFetch<MyCompanionPersonalKeys>(`${COMPANION_KEYS_MINE}/${encodeURIComponent(connectionId)}`, {
      method: 'PUT',
      body: JSON.stringify({ key }),
    }),
  remove: (connectionId: string) =>
    apiFetch<MyCompanionPersonalKeys>(`${COMPANION_KEYS_MINE}/${encodeURIComponent(connectionId)}`, {
      method: 'DELETE',
    }),
  /** « Tester » : la clé saisie, ou à défaut la clé enregistrée (`key` vide). */
  probe: (connectionId: string, key = '') =>
    apiFetch<{ models: CompanionPersonalKeyModel[] }>(
      `${COMPANION_KEYS_MINE}/${encodeURIComponent(connectionId)}/models`,
      { method: 'POST', body: JSON.stringify(key ? { key } : {}) },
    ),
}

/** Un contrat d'une ligne de doublons présumés. */
export interface ContratDuplicateItem {
  key: string
  name: string
  format: ContratFormat
  domain: string
  domain_label: string
  /** Le propriétaire (`type/CLÉ`) ; vide : aucun. */
  owner?: string
  latest_version: string | null
}

/** Une ligne : des contrats qui se ressemblent deux à deux, et pourquoi. */
export interface ContratDuplicateGroup {
  contracts: ContratDuplicateItem[]
  /** Des propriétaires différents dans la ligne : permis, mais montré. */
  owners_differ?: boolean
  pairs: { a: string; b: string; reasons: ('same_content' | 'methods' | 'name')[]; methods_share?: number }[]
}

export interface ContratDuplicates {
  groups: ContratDuplicateGroup[]
}
