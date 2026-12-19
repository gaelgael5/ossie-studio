import type { TFunction } from 'i18next'

export interface ApiErrorBody {
  error: string
  error_args?: Record<string, unknown>
}

export class ApiRequestError extends Error {
  body: ApiErrorBody
  status: number
  constructor(body: ApiErrorBody, status: number) {
    super(body.error)
    this.body = body
    this.status = status
  }
}

/**
 * Réponse perdue (ticket 00e3c301) : illisible (page HTML d'un proxy dont le délai est
 * dépassé) ou jamais reçue (coupure réseau). L'opération a pu aboutir côté serveur :
 * l'écran le dit (message traduit) et relit l'état réel au lieu de faire recommencer.
 */
export function isLostResponse(err: unknown): boolean {
  return err instanceof ApiRequestError && ['server_unreadable', 'server_unreachable'].includes(err.body.error)
}

/**
 * Le corps d'une réponse en erreur, tel que l'écran le lit (ticket c8d91e9d). Un JSON qui
 * n'est pas au format de l'application (`{"detail": …}` de FastAPI, route inconnue après un
 * déploiement partiel, proxy) affichait « Une erreur est survenue () » : il devient
 * `server_response_unexpected` avec le statut. Code distinct de `server_unreadable`
 * (volontaire) : celui-ci dit « réponse perdue, l'opération a pu aboutir » et fait relire
 * l'état (`isLostResponse`) ; une réponse lisible qui refuse n'a rien fait.
 */
export function apiErrorBody(body: unknown, status: number): ApiErrorBody {
  if (typeof body === 'object' && body !== null && !Array.isArray(body)) {
    const error = (body as { error?: unknown }).error
    if (typeof error === 'string' && error !== '') return body as ApiErrorBody
  }
  return { error: 'server_response_unexpected', error_args: { status } }
}

/** Les champs nommés par un refus de forme du serveur (`invalid_request` et
 * `error_args.problems`, ticket c8d91e9d), chacun une fois ; vide sans champ désigné. */
function refusedFields(body: ApiErrorBody): string[] {
  const problems = body.error === 'invalid_request' ? body.error_args?.problems : undefined
  if (!Array.isArray(problems)) return []
  const fields = problems.map((p) => (p as { field?: unknown }).field)
  return [...new Set(fields.filter((f): f is string => typeof f === 'string' && f !== ''))]
}

/**
 * Traduit un code d'erreur renvoyé par l'API. Un code sans traduction retombe
 * sur un message générique qui affiche le code, jamais une clef brute.
 */
export function translateError(t: TFunction, body: ApiErrorBody): string {
  // Ici et non dans `errorMessages` : plusieurs écrans appellent `translateError` sur le
  // corps reçu. Le nom du champ est un identifiant du serveur (pas de libellé par modèle,
  // réservé à Gael) : mieux que « Requête invalide. » seul pour savoir quoi corriger.
  const fields = refusedFields(body)
  if (fields.length > 0) return t('errors.invalid_request_fields', { fields: fields.join(', ') })
  return t(`errors.${body.error}`, {
    ...body.error_args,
    ...ruleReason(t, body),
    ...kindRefusal(t, body),
    ...relationRuleRefusal(t, body),
    defaultValue: t('errors.generic', { code: body.error }),
  })
}

/** Un refus par type (`kind_forbidden`) dit l'action en mot (« créer ») et le type sans son
 * genre (`cartographie-objet:serveur` donne `serveur`) : le code de l'action et la clé du
 * genre ne sont pas des textes à lire. Le titre du type, que le serveur ne donne pas, est
 * posé par l'écran qui le connaît (voir `ImportRunPanel`). */
function kindRefusal(t: TFunction, body: ApiErrorBody): { action?: string; kind?: string } {
  const args = body.error_args
  if (body.error !== 'kind_forbidden' || typeof args?.action !== 'string' || typeof args.kind !== 'string') return {}
  return {
    action: t(`kindAction.${args.action}`, { defaultValue: args.action }).toLocaleLowerCase(),
    kind: args.kind.slice(args.kind.indexOf(':') + 1),
  }
}

/** La raison d'une clé que la règle du type n'a pas pu calculer (ticket bf0709ed) : le refus
 * de la règle (`rule_code`, `detail`), traduit comme dans la fiche du type ; le message du
 * serveur (en français) si le code n'a pas de traduction. */
function ruleReason(t: TFunction, body: ApiErrorBody): { reason?: string } {
  const args = body.error_args
  if (body.error !== 'carto_key_rule_failed' || typeof args?.rule_code !== 'string') return {}
  return {
    reason: t(`cartoProblem_${args.rule_code}`, {
      detail: typeof args.detail === 'string' ? args.detail : '',
      defaultValue: typeof args.message === 'string' ? args.message : args.rule_code,
    }),
  }
}

/** Une nouvelle relation d'un diagramme dont la règle d'identifiant du type n'a pas donné de
 * clé (ticket 51f4a51c) : la raison d'origine (`reason`, un refus `key_rule_*`) traduite comme
 * à la création depuis la fiche, la clé obtenue par la règle étant `rule_key`. La personne n'a
 * jamais vu la clé provisoire : la relation est nommée par son nom. */
function relationRuleRefusal(t: TFunction, body: ApiErrorBody): { because?: string; context?: string } {
  const args = body.error_args
  const reason = args?.reason
  if (body.error !== 'carto_model_relation_refused' || typeof reason !== 'string' || !reason.startsWith('key_rule_')) return {}
  const because = translateError(t, { error: `carto_${reason}`, error_args: { ...args, key: args?.rule_key } })
  return { because, context: 'key_rule' }
}

/**
 * Messages à afficher pour une erreur : la liste des erreurs de champ quand
 * l'API renvoie `invalid_request` avec des codes de champ, sinon le message du
 * code lui-même.
 */
export function errorMessages(t: TFunction, err: unknown): string[] {
  if (!(err instanceof ApiRequestError)) return [t('errors.generic', { code: 'unknown' })]
  const fields = err.body.error_args?.fields
  if (err.body.error === 'invalid_request' && Array.isArray(fields)) {
    return (fields as string[]).map((code) =>
      t(`fields.${code}`, { ...err.body.error_args, defaultValue: t('errors.generic', { code }) }),
    )
  }
  return [translateError(t, err.body)]
}
