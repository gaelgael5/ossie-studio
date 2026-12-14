import { type ReactNode, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { ImportModelsCiting } from './ImportModelsCiting'
import { ImportReadingNotes } from './ImportReadingNotes'
import { Link } from 'react-router-dom'
import type {
  ImportDiagnosis,
  ImportErrorGroup,
  ImportErrorObject,
  ImportForceableLine,
  ImportTag,
  ImportTaggedLine,
  ImportTrial,
  ImportTrialDifference,
  ImportTrialError,
  ImportUsage,
} from '../apiClient'
import { errorMessages } from '../errors'
import { explainProblem } from './templateHint'

// Compte rendu d'un essai ou d'un import (tickets cda9c43a, a909dc66) : compteurs,
// erreurs rattachées à leur ligne du fichier, différences avec les valeurs actuelles,
// et — selon la stratégie de suppression (ticket 6d36073b) — les éléments supprimés
// et les absents gardés, avec la raison (et les utilisations qui retiennent un élément).

/** Un nom qui mène à sa fiche quand la cible en a une. */
export function ItemLink({ to, children }: { to: string | null | undefined; children: ReactNode }) {
  return to ? <Link to={to}>{children}</Link> : <>{children}</>
}

/** Une utilisation : la relation (son type), et l'objet à son autre bout. */
export function UsageLine({ usage, itemPath }: { usage: ImportUsage; itemPath?: (ref: string) => string }) {
  const { t } = useTranslation()
  const other = usage.other
  return (
    <>
      {usage.type_title} <ItemLink to={itemPath?.(usage.ref)}>{usage.name || usage.key}</ItemLink>{' '}
      {t(usage.role === 'target' ? 'refImportUsageFrom' : 'refImportUsageTo')}{' '}
      <ItemLink to={other.ref ? itemPath?.(other.ref) : null}>{other.name ?? other.key ?? other.ref}</ItemLink>
      {other.type_title ? ` (${other.type_title})` : ''}
    </>
  )
}

function Absent({ d, itemPath }: { d: ImportTrialDifference; itemPath?: (ref: string) => string }) {
  const { t } = useTranslation()
  if (d.kind === 'deleted') return <>{t('refImportDiffDeleted')}</>
  return (
    <>
      {t('refImportDiffKept', { reason: t(`refImportKeptReason_${d.reason ?? 'strategy_keep'}`) })}
      {(d.usages ?? []).length > 0 ? (
        <ul className="plain-list">
          {(d.usages ?? []).map((u) => (
            <li key={u.ref}>
              <UsageLine usage={u} itemPath={itemPath} />
            </li>
          ))}
        </ul>
      ) : null}
    </>
  )
}

/** Un tag d'une ligne (ticket 43478978) : « pays : XX absente du référentiel Pays ». */
export function TagText({ tag }: { tag: ImportTag }) {
  const { t } = useTranslation()
  return <>{t('refImportTag', { property: tag.properties.join(' + '), value: tag.value, referentiel: tag.title })}</>
}

/** Les lignes taguées d'un compte rendu ; `refuse` : les cases « Refuser » (revue
 * avant l'import), sinon la liste dit lesquelles ont été refusées. */
export function TaggedLines({
  lines,
  refuse,
  add,
}: {
  lines: ImportTaggedLine[]
  refuse?: { refused: Set<string>; onToggle: (where: string) => void }
  /** « Ajouter au référentiel » (ticket dbec182b) : `refusal` dit pourquoi une valeur ne
   *  peut pas être ajoutée seule (null : elle peut ; undefined : pas encore su). */
  add?: { refusal: (tag: ImportTag) => string | null | undefined; busy: (tag: ImportTag) => boolean; onAdd: (tag: ImportTag) => void }
}) {
  const { t } = useTranslation()
  if (lines.length === 0) return null
  return (
    <ul className="plain-list small ref-import-tagged" aria-label={t('refImportTaggedList')}>
      {lines.map((line) => (
        <li key={line.where} className="row">
          {refuse ? (
            <label className="row">
              <input
                type="checkbox"
                checked={refuse.refused.has(line.where)}
                onChange={() => refuse.onToggle(line.where)}
                aria-label={t('refImportRefuseLine', { where: line.where, key: line.key })}
              />
              {t('refImportRefuse')}
            </label>
          ) : line.refused ? (
            <span className="badge badge-danger">{t('refImportRefusedBadge')}</span>
          ) : null}
          <span>
            <strong>{line.key}</strong> {t('refImportDiffWhere', { where: line.where })}{' '}
            <span className="muted">({t(`refImportTaggedKind_${line.kind}`)})</span> —{' '}
            {line.tags.map((tag, i) => (
              <span key={i}>
                {i > 0 ? ' · ' : ''}
                <TagText tag={tag} />
                {add ? <AddButton tag={tag} add={add} /> : null}
              </span>
            ))}
          </span>
        </li>
      ))}
    </ul>
  )
}

function AddButton({
  tag,
  add,
}: {
  tag: ImportTag
  add: { refusal: (tag: ImportTag) => string | null | undefined; busy: (tag: ImportTag) => boolean; onAdd: (tag: ImportTag) => void }
}) {
  const { t } = useTranslation()
  const refusal = add.refusal(tag)
  if (refusal === undefined) return null
  if (refusal) {
    return (
      <span className="muted small" title={t(`refImportAddRefused_${refusal}`)}>
        {' '}
        {t('refImportAddImpossible')}
        <span className="sr-only">{t(`refImportAddRefused_${refusal}`)}</span>
      </span>
    )
  }
  return (
    <>
      {' '}
      <button
        type="button"
        className="btn btn-sm"
        disabled={add.busy(tag)}
        aria-label={t('refImportAddValueOf', { value: tag.value, referentiel: tag.title })}
        onClick={() => add.onAdd(tag)}
      >
        {t('refImportAddValue')}
      </button>
    </>
  )
}

/** Le choix « forcer » de l'essai (ticket 976a3dc3) : les clés cochées, une case, et
 * « Tout forcer », qui reçoit toutes les clés forçables du compte rendu. */
export interface ForceChoice {
  forced: Set<string>
  onToggle: (key: string) => void
  onAll: (keys: string[]) => void
  busy?: boolean
}

/**
 * Les relations encore utilisées dont le fichier change la source ou la cible (ticket
 * 976a3dc3, Gael : « quand c'est un import il faut plutôt demander si on veut forcer la
 * modification »). Un bloc à part des autres erreurs, cases visibles sans rien déplier :
 * une case « forcer » par relation et « Tout forcer » ; une relation forcée reste dans la
 * liste, cochée, pour pouvoir la décocher. Sans `force` (compte rendu d'un import fait,
 * page d'une exécution), la liste dit lesquelles ont été forcées.
 */
export function ForceableLines({ lines, force }: { lines: ImportForceableLine[]; force?: ForceChoice }) {
  const { t } = useTranslation()
  if (lines.length === 0) return null
  // Toutes les clés, et non celles des 200 premières erreurs : « Tout forcer » les vise toutes.
  const keys = [...new Set(lines.map((line) => line.key).filter(Boolean))]
  const all = force ? keys.every((key) => force.forced.has(key)) : true
  const title = t(force ? 'refImportForceTitle' : 'refImportForceDoneTitle', { count: lines.length })
  return (
    <section className="ref-error-group ref-import-forceable" aria-label={title}>
      <div className="ref-error-group-head">
        <span className="text-warn">{title}</span>
        {force ? (
          <button type="button" className="btn btn-sm" disabled={all || force.busy} onClick={() => force.onAll(keys)}>
            {t('refImportForceAll')}
          </button>
        ) : null}
      </div>
      {force ? <p className="muted small">{t('refImportForceHelp')}</p> : null}
      <ul className="plain-list small">
        {lines.map((line) => (
          <li key={`${line.where}-${line.key}`} className="row">
            {force ? (
              <label className="row">
                <input
                  type="checkbox"
                  checked={force.forced.has(line.key)}
                  disabled={force.busy}
                  onChange={() => force.onToggle(line.key)}
                  aria-label={t('refImportForceLine', { key: line.key, where: line.where })}
                />
                {t('refImportForce')}
              </label>
            ) : line.forced ? (
              <span className="badge badge-warn">{t('refImportForcedBadge')}</span>
            ) : null}
            <span className={line.forced ? '' : 'text-danger'}>
              <strong>{line.where}</strong> — {line.message}
            </span>
          </li>
        ))}
      </ul>
    </section>
  )
}

export function shownCell(value: unknown): string {
  if (value === undefined || value === null) return ''
  return typeof value === 'object' ? JSON.stringify(value) : String(value)
}

export function shownDate(iso: string, locale: string): string {
  const date = new Date(iso)
  return Number.isNaN(date.getTime()) ? iso : date.toLocaleString(locale, { dateStyle: 'short', timeStyle: 'short' })
}

export function ImportReport({
  report,
  source,
  itemPath,
  download,
  after = false,
  onDeleteObject,
  force,
}: {
  report: ImportTrial
  /** Les cases « forcer » du résultat de l'essai (ticket 976a3dc3) ; absent, la liste des
   * relations forçables est en lecture seule. */
  force?: ForceChoice
  /** Le compte rendu d'un import fait, pas d'un essai (avertissements au passé). */
  after?: boolean
  source?: string
  /** La fiche d'un élément (cartographie), pour les liens des absents gardés. */
  itemPath?: (ref: string) => string
  /** Le compte rendu des erreurs en CSV (ticket 941de5c4) : le fichier et son nom. */
  download?: { fetch: () => Promise<Blob>; name: string }
  /** « Supprimer » un objet existant cité par une erreur de dédoublonnage (ticket
   * 468a71e0) ; absent (lecture seule, page d'une exécution passée) : pas de bouton. */
  onDeleteObject?: (ref: string) => Promise<void>
}) {
  const { t } = useTranslation()
  const csv = download && (report.template_problems.length > 0 || (report.errors ?? 0) > 0) ? <DownloadErrors download={download} /> : null
  if (report.template_problems.length > 0) {
    return (
      <div className="stack" role="status">
        {csv}
        {report.template_problems.map((p, i) => {
          // Le template essayé (`source`) donne l'extrait de la ligne fautive et
          // permet d'expliquer le message du moteur (ticket 79e85292).
          const explained = source === undefined ? null : explainProblem(p, source)
          return (
            <div key={i} className="stack template-problem">
              <p className="text-danger">
                {p.line ? t('refImportTemplateLine', { line: p.line }) : ''} {p.message}
              </p>
              {explained?.excerpt ? (
                <pre className="template-excerpt" aria-label={t('refImportTemplateExcerpt')}>
                  {explained.excerpt.text}
                  {'\n'}
                  <span className="text-danger">{explained.excerpt.caret}</span>
                </pre>
              ) : null}
              {explained?.reason ? <p>{t(`refImportTemplateReason_${explained.reason.key}`, { token: explained.reason.token })}</p> : null}
              {explained?.hints.map((h) => (
                <p key={h} className="muted">
                  {t(`refImportTemplateHint_${h}`)}
                </p>
              ))}
            </div>
          )
        })}
      </div>
    )
  }
  // Les relations forçables ont leur bloc (ticket 976a3dc3) : retirées des autres erreurs,
  // qui les montreraient deux fois. Un compte rendu d'avant ce ticket (journal) n'a pas la
  // liste : elles restent alors parmi les erreurs.
  const forceable = report.forceable_lines ?? []
  const apart = (code: string) => forceable.length > 0 && code === FORCEABLE_CODE
  const errorGroups = (report.error_groups ?? []).filter((g) => !apart(g.code))
  const errorDetails = (report.error_details ?? []).filter((e) => !apart(e.code))
  return (
    <div className="stack" role="status">
      <ImportReadingNotes notes={report.reading_notes} />
      <div className="ref-counters">
        <span>{t('refImportLines', { count: report.lines ?? 0 })}</span>
        {/* Fond primaire : sans fond, le texte blanc du badge était illisible (ticket 21e44635). */}
        <span className="badge badge-ok">{t('refImportNew', { count: report.new ?? 0 })}</span>
        <span className="badge badge-warn">{t('refImportModified', { count: report.modified ?? 0 })}</span>
        {/* Ticket 91d9830f : les relations dont la source ou la cible change sont comptées à
            part, « pour que la personne les voie avant d'importer » ; le badge n'apparaît
            que s'il y en a (les référentiels n'en ont jamais). */}
        {report.replaced ? (
          <span className="badge badge-warn" title={t('refImportReplacedHelp')}>
            {t('refImportReplaced', { count: report.replaced })}
          </span>
        ) : null}
        <span className="badge badge-muted">{t('refImportUnchanged', { count: report.unchanged ?? 0 })}</span>
        {report.deleted ? (
          <span className="badge badge-danger">{t('refImportDeleted', { count: report.deleted })}</span>
        ) : null}
        {report.kept ? <span className="badge badge-muted">{t('refImportKept', { count: report.kept })}</span> : null}
        {report.kept_in_use ? (
          <span className="badge badge-warn">{t('refImportKeptInUseBadge', { count: report.kept_in_use })}</span>
        ) : null}
        <span className="badge badge-danger">{t('refImportErrors', { count: report.errors ?? 0 })}</span>
        {report.tagged ? <span className="badge badge-warn">{t('refImportTagged', { count: report.tagged })}</span> : null}
        {report.refused ? <span className="badge badge-danger">{t('refImportRefusedCount', { count: report.refused })}</span> : null}
        {report.forced ? <span className="badge badge-warn">{t('refImportForcedCount', { count: report.forced })}</span> : null}
      </div>
      <ImportModelsCiting models={report.models_citing ?? []} after={after} />
      {csv}
      <TaggedLines lines={report.tagged_lines ?? []} />
      <ForceableLines lines={forceable} force={force} />
      {report.diagnosis ? <Diagnosis diagnosis={report.diagnosis} /> : null}
      {errorGroups.length > 0 ? (
        <ErrorGroups groups={errorGroups} details={errorDetails} objects={{ itemPath, onDelete: onDeleteObject }} />
      ) : errorDetails.length > 0 ? (
        <ErrorLines errors={errorDetails} objects={{ itemPath, onDelete: onDeleteObject }} />
      ) : null}
      {(report.differences ?? []).length > 0 ? (
        <ul className="plain-list small" aria-label={t('refImportDifferences')}>
          {(report.differences ?? []).map((d, i) => (
            <li key={i}>
              <strong>
                <ItemLink to={d.ref ? itemPath?.(d.ref) : null}>{d.key}</ItemLink>
              </strong>{' '}
              {d.where ? `${t('refImportDiffWhere', { where: d.where })} ` : '— '}
              {d.kind === 'new' ? (
                t('refImportDiffNew')
              ) : d.kind === 'deleted' || d.kind === 'kept' ? (
                <Absent d={d} itemPath={itemPath} />
              ) : (
                <>
                  {d.kind === 'replaced' ? <span className="badge badge-warn">{t('refImportDiffReplaced')}</span> : null}{' '}
                  {(d.changes ?? []).map((c) => `${c.property} : ${shownCell(c.before)} → ${shownCell(c.after)}`).join(' · ')}
                </>
              )}
            </li>
          ))}
        </ul>
      ) : null}
    </div>
  )
}

/** Ce qu'il faut pour lister les objets existants d'une erreur de dédoublonnage. */
interface ObjectActions {
  itemPath?: (ref: string) => string
  onDelete?: (ref: string) => Promise<void>
}

/** Les erreurs ligne à ligne (rendues par le serveur, 200 au plus). */
function ErrorLines({ errors, objects }: { errors: ImportTrialError[]; objects?: ObjectActions }) {
  const { t } = useTranslation()
  return (
    <ul className="plain-list" aria-label={t('refImportErrorList')}>
      {errors.map((e, i) => {
        // Une erreur du template a son libellé ; un refus du document porte le
        // message de l'écriture commune, le même que par MCP (ticket 1612cce4).
        const label = t(`refValueError_${e.code}`, { defaultValue: '' })
        return (
          <li key={i} className="text-danger small">
            <strong>{e.where}</strong> —{' '}
            {label ? (
              <>
                {label}
                {e.field ? ` (${e.field})` : ''}
                {e.path ? ` ${e.path}` : ''}
                {e.expected ? ` → ${e.expected}` : ''}
                {e.message && e.code !== 'key_duplicate' ? ` : ${e.message}` : ''}
              </>
            ) : (
              e.message || e.code
            )}
            {(e.objects ?? []).length > 0 ? <ErrorObjects items={e.objects ?? []} actions={objects} /> : null}
          </li>
        )
      })}
    </ul>
  )
}

/**
 * Les objets existants en cause d'une erreur de dédoublonnage (ticket 468a71e0, Gael :
 * « si on est pas sure on peut prévoir de pouvoir lister les éléments avec un bouton
 * supprimer directement dans l'erreur ») : type, clé, nom, lien vers la fiche, et
 * « Supprimer », qui se confirme. La suppression est celle de la fiche : un refus
 * (objet dans un modèle, utilisé par une relation, verrouillé) est dit sous l'objet.
 */
function ErrorObjects({ items, actions }: { items: ImportErrorObject[]; actions?: ObjectActions }) {
  const { t } = useTranslation()
  const [asking, setAsking] = useState<string | null>(null)
  const [busy, setBusy] = useState<string | null>(null)
  const [failed, setFailed] = useState<{ ref: string; error: unknown } | null>(null)
  const remove = async (ref: string) => {
    if (!actions?.onDelete) return
    setAsking(null)
    setBusy(ref)
    setFailed(null)
    try {
      await actions.onDelete(ref)
    } catch (error) {
      setFailed({ ref, error })
    } finally {
      setBusy(null)
    }
  }
  return (
    <ul className="plain-list ref-error-objects" aria-label={t('refImportDedupObjects')}>
      {items.map((o) => (
        <li key={o.ref} className="row">
          <span>
            {o.type_title}{' '}
            <strong>
              <ItemLink to={actions?.itemPath?.(o.ref)}>{o.key}</ItemLink>
            </strong>
            {o.name && o.name !== o.key ? ` — ${o.name}` : ''}{' '}
            <span className="muted">
              ({[...(o.by_key ? [t('refImportDedupByKey')] : []), ...o.by.map((name) => t('refImportDedupBy', { name }))].join(', ')})
            </span>
          </span>
          {actions?.onDelete ? (
            <button
              type="button"
              className="btn btn-sm btn-danger"
              disabled={busy !== null}
              aria-busy={busy === o.ref}
              aria-label={t('refImportDedupDeleteOf', { key: o.key })}
              onClick={() => setAsking(o.ref)}
            >
              {t('refPanelDelete')}
            </button>
          ) : null}
          {asking === o.ref ? (
            <span role="alertdialog" aria-label={t('refImportDedupDeleteConfirm', { key: o.key, type: o.type_title })} className="row">
              <span>{t('refImportDedupDeleteConfirm', { key: o.key, type: o.type_title })}</span>
              <button type="button" className="btn btn-sm" onClick={() => setAsking(null)}>
                {t('cancelEdit')}
              </button>
              <button type="button" className="btn btn-sm btn-danger" onClick={() => void remove(o.ref)}>
                {t('refPanelDelete')}
              </button>
            </span>
          ) : null}
          {failed?.ref === o.ref ? (
            <span className="text-danger" role="alert">
              {errorMessages(t, failed.error).join(' ')}
            </span>
          ) : null}
        </li>
      ))}
    </ul>
  )
}

/** Les erreurs dont le message est propre à chaque ligne : le titre d'un groupe est alors
 * leur libellé. Dédoublonnage (ticket 468a71e0) : le message nomme la ligne et les objets ;
 * relation encore utilisée dont un bout change (ticket 91d9830f) : il nomme la relation,
 * le bout, d'où à où, et les modèles ou relations qui l'utilisent. */
function isPerLineCode(code: string): boolean {
  return code.startsWith('import_dedup_') || code === FORCEABLE_CODE
}

/** Le code des lignes qu'une case « forcer » remplace (ticket 976a3dc3). */
const FORCEABLE_CODE = 'import_relation_ends_in_use'

/** Le champ d'un groupe, lisible : « $.cible » → « cible ». */
function fieldLabel(field: string): string {
  return field.replace(/^\$\.?/, '')
}

/**
 * Les erreurs regroupées par cause et par valeur (ticket 6a8b5e78, Gael : « quand
 * c'est un problème de relation… c'est compliqué de trouver le problème »). Un bloc
 * par groupe, du plus grand au plus petit : le message type, le nombre de lignes et
 * de valeurs distinctes, les valeurs les plus fréquentes ; « Voir les lignes » déplie
 * les messages de ce groupe parmi ceux rendus ligne à ligne.
 */
function ErrorGroups({
  groups,
  details,
  objects,
}: {
  groups: ImportErrorGroup[]
  details: ImportTrialError[]
  objects?: ObjectActions
}) {
  const { t } = useTranslation()
  const [open, setOpen] = useState<Set<number>>(new Set())
  return (
    <div className="stack ref-error-groups" aria-label={t('refImportErrorGroups')}>
      {groups.map((g, i) => {
        const label = t(`refValueError_${g.code}`, { defaultValue: '' })
        const title = (isPerLineCode(g.code) && label) || g.message || label || g.code
        const mine = details.filter((e) => e.code === g.code && (e.field || e.path || '') === g.field)
        const shown = open.has(i)
        return (
          <section key={i} className="ref-error-group" aria-label={title}>
            <div className="ref-error-group-head">
              <span className="text-danger">{title}</span>
              <span className="muted small">
                {[
                  g.field ? fieldLabel(g.field) : '',
                  t('refImportGroupLines', { count: g.lines }),
                  g.distinct > 0 ? t('refImportGroupDistinct', { count: g.distinct }) : '',
                ]
                  .filter(Boolean)
                  .join(' · ')}
              </span>
            </div>
            {g.values.length > 0 ? (
              <div className="ref-error-values" aria-label={t('refImportGroupValues')}>
                {g.values.map((v) => (
                  <span key={v.value} className="ref-error-value" title={t('refImportGroupFirst', { where: v.where })}>
                    <span className="mono">{v.value}</span>
                    {v.count > 1 ? <span className="muted"> ×{v.count}</span> : null}
                  </span>
                ))}
                {g.distinct > g.values.length ? <span className="muted small">{t('refImportGroupMore', { count: g.distinct - g.values.length })}</span> : null}
              </div>
            ) : null}
            {mine.length > 0 ? (
              <button
                type="button"
                className="link-button small"
                aria-expanded={shown}
                onClick={() =>
                  setOpen((prev) => {
                    const next = new Set(prev)
                    if (next.has(i)) next.delete(i)
                    else next.add(i)
                    return next
                  })
                }
              >
                {shown ? t('refImportGroupHide') : t('refImportGroupShow', { count: mine.length })}
              </button>
            ) : null}
            {shown ? <ErrorLines errors={mine} objects={objects} /> : null}
          </section>
        )
      })}
    </div>
  )
}

/**
 * Diagnostic d'ensemble (ticket 94ad0499) : quand la plupart des lignes échouent
 * sur une extrémité introuvable, les clés produites face aux clés existantes, les
 * rapprochements trouvés et l'écart commun — préfixe, casse, mauvais type… — pour
 * voir la cause d'un coup d'œil.
 */
function Diagnosis({ diagnosis: d }: { diagnosis: ImportDiagnosis }) {
  const { t } = useTranslation()
  return (
    <section className="ref-diagnosis" aria-label={t('refImportDiagnosis')}>
      <div className="ref-diagnosis-title">{t('refImportDiagnosisTitle', { field: d.field, count: d.lines })}</div>
      {d.common ? (
        <p className="ref-diagnosis-common">
          {t(`refImportCommon_${d.common.how}`, { part: d.common.part ?? '', type: d.common.type ?? '', count: d.common.count, of: d.common.of })}
        </p>
      ) : null}
      <div className="ref-diagnosis-columns">
        <div>
          <div className="ref-diagnosis-label">{t('refImportProduced')}</div>
          <ul className="plain-list mono small">
            {d.produced.map((v) => (
              <li key={v}>{v}</li>
            ))}
          </ul>
        </div>
        <div>
          <div className="ref-diagnosis-label">{t('refImportExisting')}</div>
          {d.existing.length === 0 ? <p className="muted small">{t('refImportExistingNone')}</p> : null}
          {d.existing.map((e) => (
            <div key={e.type} className="small">
              <span>{t('refImportExistingType', { title: e.title, count: e.count })}</span>{' '}
              <span className="mono muted">{e.keys.join(', ')}</span>
            </div>
          ))}
        </div>
      </div>
      {d.near.length > 0 ? (
        <div>
          <div className="ref-diagnosis-label">{t('refImportNear')}</div>
          <ul className="plain-list small" aria-label={t('refImportNear')}>
            {d.near.map((n) => (
              <li key={n.value}>
                <span className="mono">{n.value}</span> → <span className="mono">{n.match}</span>{' '}
                <span className="muted">({t(`refImportNear_${n.how}`, { part: n.part ?? '' })})</span>
              </li>
            ))}
          </ul>
        </div>
      ) : (
        <p className="muted small">{t('refImportNearNone')}</p>
      )}
    </section>
  )
}

/**
 * « Télécharger les erreurs (CSV) » (ticket 941de5c4, Gael : « colonne 1 le numéro
 * de la ligne qui plante, colonne 2 le message, ensuite la ligne complète du fichier
 * source ») : le serveur relit tout le fichier, toutes les erreurs y sont.
 */
function DownloadErrors({ download }: { download: { fetch: () => Promise<Blob>; name: string } }) {
  const { t } = useTranslation()
  const [busy, setBusy] = useState(false)
  const [failed, setFailed] = useState(false)
  const save = async () => {
    setBusy(true)
    setFailed(false)
    try {
      const blob = await download.fetch()
      const url = URL.createObjectURL(blob)
      const link = document.createElement('a')
      link.href = url
      link.download = download.name
      document.body.appendChild(link)
      link.click()
      link.remove()
      URL.revokeObjectURL(url)
    } catch {
      setFailed(true)
    } finally {
      setBusy(false)
    }
  }
  return (
    <div className="row ref-errors-download">
      <button type="button" className="btn btn-sm" disabled={busy} onClick={() => void save()}>
        {busy ? t('refImportErrorsCsvBusy') : t('refImportErrorsCsv')}
      </button>
      {failed ? <span className="text-danger small">{t('refImportErrorsCsvFailed')}</span> : null}
    </div>
  )
}
