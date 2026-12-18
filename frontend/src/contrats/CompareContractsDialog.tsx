import { useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { api } from '../apiClient'
import type { TFunction } from 'i18next'
import type {
  ContratFormat,
  ContratCodeMethod,
  ContratCompareField,
  ContratCompareFieldState,
  ContratCompareSection,
  ContratCompareState,
  ContratCompared,
  ContratComparison,
} from '../apiClient'
import { errorMessages } from '../errors'
import { ErrorList } from '../components/ErrorList'
import { AssociateStep } from './AssociateStep'
import { CodeMethodLinks } from './CodeOrigin'
import { technologyLabel } from './MessagesContract'
import { useSpaceCapabilities } from '../spaceCapabilities'

// « Associer… » (ticket e4e7018f, epic 041b09e0) : avant d'associer des contrats, la fenêtre
// compare leurs méthodes pour « aider l'utilisateur à ne pas se tromper » (Gael, 17/12/2026).
// Le calcul est fait par le serveur (`contrats/compare.py`, où les états et les seuils sont
// définis) ; l'écran affiche. La fenêtre est faite d'étapes (`step`) : la première compare ;
// « Continuer → » ouvre la seconde, l'association elle-même (ticket 551113b9, `AssociateStep`).

const STATE_CLASS: Record<ContratCompareState, string> = {
  same: 'badge-ok',
  close: 'badge-warn',
  different: 'badge-danger',
  missing: 'badge-danger',
}
const FIELD_CLASS: Record<ContratCompareFieldState, string> = {
  same: 'badge-ok',
  minor: 'badge-ok',
  extra: 'badge-warn',
  missing: 'badge-warn',
  required: 'badge-danger',
  type: 'badge-danger',
}

const percent = (value: number) => Math.round(value * 100)

// Ce que la fenêtre compare dépend du format : une méthode d'API, un fichier d'un contrat de
// fichiers, un message (« canal / message ») d'un contrat MOM. Les textes qui nomment cette unité
// ont une variante par format (contexte i18next `_fichiers`, `_messages`) ; les autres formats
// gardent le texte de base (« méthode »).
const unit = (format: ContratFormat | undefined) => ({ context: format })

/** La valeur d'un trait, dans les mots de l'écran : la technologie par son libellé. */
function traitValue(t: TFunction, trait: string, value: string): string {
  if (!value) return '—'
  return trait === 'technology' ? technologyLabel(t, value) : value
}

export function CompareContractsDialog({
  spaceId,
  branchId,
  keys,
  onClose,
  onAssociated,
}: {
  spaceId: string
  branchId: string
  /** Les contrats cochés, dans l'ordre où ils l'ont été : le premier est la référence. */
  keys: string[]
  onClose: () => void
  /** Après l'association (étape 2) : la page vide la sélection et relit la liste. */
  onAssociated: () => void
}) {
  const { t } = useTranslation()
  const [step, setStep] = useState<'compare' | 'associate'>('compare')
  const [reference, setReference] = useState(keys[0])
  const [onlyGaps, setOnlyGaps] = useState(false)
  // La méthode dont on lit le détail ; null : le tableau.
  const [method, setMethod] = useState<string | null>(null)
  const table = useQuery({
    queryKey: ['contratsCompare', spaceId, branchId, keys, reference],
    queryFn: () => api.compareContrats(spaceId, branchId, keys, reference),
  })
  const data = table.data
  const title = t(step === 'compare' ? 'contratCompareTitle' : 'contratAssociateTitle', unit(data?.format))
  return (
    <div className="modal-backdrop">
      <div
        role="dialog"
        aria-modal="true"
        aria-label={title}
        className="panel modal-panel stack contrats-compare"
        onKeyDown={(e) => {
          if (e.key === 'Escape') onClose()
        }}
      >
        <div className="row modal-head">
          <h2>{title}</h2>
          <button type="button" className="btn btn-sm" onClick={onClose}>
            {t('contratCompareClose')}
          </button>
        </div>
        {step === 'associate' ? (
          <AssociateStep
            spaceId={spaceId}
            branchId={branchId}
            keys={keys}
            initialKept={reference}
            onBack={() => setStep('compare')}
            onDone={onAssociated}
          />
        ) : (
          <>
            <p className="muted small">{t('contratCompareIntro', unit(data?.format))}</p>
            <div className="row contrats-compare-options">
              <label className="row">
                <span>{t('contratCompareReference')}</span>
                <select
                  className="input"
                  aria-label={t('contratCompareReference')}
                  value={reference}
                  onChange={(e) => {
                    setReference(e.target.value)
                    setMethod(null)
                  }}
                >
                  {keys.map((key) => (
                    <option key={key} value={key}>
                      {data?.contracts.find((c) => c.key === key)?.name ?? key} ({key})
                    </option>
                  ))}
                </select>
              </label>
              <label className="row">
                <input type="checkbox" checked={onlyGaps} onChange={(e) => setOnlyGaps(e.target.checked)} />
                <span>{t('contratCompareOnlyGaps')}</span>
              </label>
            </div>
            <ErrorList messages={table.error ? errorMessages(t, table.error) : []} />
            {table.isPending ? <span className="spinner" aria-label="…" /> : null}
            {data ? (
              method === null ? (
                <CompareTable data={data} onlyGaps={onlyGaps} onOpen={setMethod} />
              ) : (
                <MethodDetail
                  spaceId={spaceId}
                  branchId={branchId}
                  keys={keys}
                  reference={data.reference}
                  contracts={data.contracts}
                  method={method}
                  onlyGaps={onlyGaps}
                  onBack={() => setMethod(null)}
                />
              )
            ) : null}
            <div className="row">
              <button
                type="button"
                className="btn btn-primary btn-sm"
                disabled={!data}
                onClick={() => setStep('associate')}
              >
                {t('contratCompareContinue')}
              </button>
            </div>
          </>
        )}
      </div>
    </div>
  )
}

function ContractHead({ contract, data }: { contract: ContratCompared; data: ContratComparison }) {
  const { t } = useTranslation()
  const similarity = data.similarity[contract.key]
  return (
    <div className="stack stack-tight contrats-compare-head">
      <strong>{contract.name}</strong>
      <span className="mono small">{contract.key}</span>
      <span className="small">
        {contract.version ? t('contratCompareVersion', { version: contract.version }) : null}
        {contract.view ? ` · ${t('contratCompareView', { view: contract.view_label || contract.view })}` : null}
      </span>
      <span className="muted small">{contract.domain_label}</span>
      {contract.status !== 'ok' ? (
        <span className="carto-model-warn small">
          {t(`contratCompareStatus.${contract.status}`, { version: contract.version, error: contract.error })}
        </span>
      ) : null}
      {similarity !== undefined ? <span className="small">{t('contratCompareSimilarity', { percent: percent(similarity) })}</span> : null}
    </div>
  )
}

function CompareTable({
  data,
  onlyGaps,
  onOpen,
}: {
  data: ContratComparison
  onlyGaps: boolean
  onOpen: (method: string) => void
}) {
  const { t } = useTranslation()
  const reference = data.contracts.find((c) => c.key === data.reference)!
  const others = data.contracts.filter((c) => c.key !== data.reference)
  const notSame = others.filter((c) => data.similarity[c.key] !== undefined && data.similarity[c.key] < data.threshold)
  if (!data.supported) {
    return (
      <>
        <p className="carto-model-warn">{t('contratCompareUnsupported', { format: t(`contratFormatLabel.${data.format}`) })}</p>
        <div className="contrats-compare-heads">
          {data.contracts.map((c) => (
            <ContractHead key={c.key} contract={c} data={data} />
          ))}
        </div>
      </>
    )
  }
  const rows = onlyGaps ? data.rows.filter((r) => Object.values(r.cells).some((c) => c.state !== 'same')) : data.rows
  const hasExtras = others.some((c) => (data.extras[c.key] ?? []).length > 0)
  return (
    <>
      {notSame.map((c) => (
        <p key={c.key} role="alert" className="carto-model-warn">
          {t('contratCompareNotSame', { name: c.name, percent: percent(data.similarity[c.key]) })}
        </p>
      ))}
      {/* Un trait de tout le contrat qui diffère (la technologie d'un contrat de messages) se dit en
          tête, pas seulement ligne par ligne (ticket bfbd89dd). */}
      {(data.trait_gaps ?? []).map((g) => (
        <p key={`${g.key}:${g.trait}`} role="alert" className="carto-model-warn">
          {t(`contratCompareTraitGap.${g.trait}`, {
            name: others.find((c) => c.key === g.key)?.name ?? g.key,
            value: traitValue(t, g.trait, g.value),
            reference: traitValue(t, g.trait, g.reference),
          })}
        </p>
      ))}
      {reference.status !== 'ok' ? <p className="carto-model-warn">{t('contratCompareReferenceUnreadable')}</p> : null}
      <div className="contrats-compare-scroll">
        <table className="table contrats-compare-table">
          <thead>
            <tr>
              <th>
                <span className="muted small">
                  {t('contratCompareMethod', unit(data.format))} · {t('contratCompareReference')}
                </span>
                <ContractHead contract={reference} data={data} />
              </th>
              {others.map((c) => (
                <th key={c.key}>
                  <ContractHead contract={c} data={data} />
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {rows.map((row) => (
              <tr key={row.key} className="row-clickable" onClick={() => onOpen(row.key)}>
                <td className="mono">
                  {/* Toute la ligne s'ouvre ; le bouton la rend joignable au clavier. */}
                  <button
                    type="button"
                    className="btn-link mono"
                    onClick={(e) => {
                      e.stopPropagation()
                      onOpen(row.key)
                    }}
                  >
                    {row.label}
                  </button>
                </td>
                {others.map((c) => {
                  const cell = row.cells[c.key]
                  if (!cell) {
                    return (
                      <td key={c.key} className="muted small">
                        {t('contratCompareNotRead')}
                      </td>
                    )
                  }
                  const reasons = cell.reasons.map((r) => t(`contratCompareReason.${r}`)).join(', ')
                  return (
                    <td key={c.key} title={reasons || undefined}>
                      <span className={`badge ${STATE_CLASS[cell.state]}`}>{t(`contratCompareState.${cell.state}`)}</span>
                      {reasons ? <span className="muted small contrats-compare-reasons"> {reasons}</span> : null}
                    </td>
                  )
                })}
              </tr>
            ))}
            {reference.status === 'ok' && data.rows.length === 0 ? (
              <tr>
                <td colSpan={others.length + 1} className="muted">
                  {t('contratCompareNoMethod', unit(data.format))}
                </td>
              </tr>
            ) : null}
            {onlyGaps && rows.length === 0 && data.rows.length > 0 ? (
              <tr>
                <td colSpan={others.length + 1} className="muted">
                  {t('contratCompareNoGap', unit(data.format))}
                </td>
              </tr>
            ) : null}
            {!onlyGaps || hasExtras ? (
              <tr className="contrats-compare-extras">
                <th scope="row">{t('contratCompareExtras')}</th>
                {others.map((c) => {
                  const extras = data.extras[c.key]
                  return (
                    <td key={c.key}>
                      {extras === undefined ? (
                        <span className="muted small">{t('contratCompareNotRead')}</span>
                      ) : extras.length === 0 ? (
                        <span className="muted small">{t('contratCompareNoExtra')}</span>
                      ) : (
                        <ul className="contrats-compare-extra-list">
                          {extras.map((e) => (
                            <li key={e.key}>
                              <button type="button" className="btn-link mono small" onClick={() => onOpen(e.key)}>
                                {e.label}
                              </button>
                            </li>
                          ))}
                        </ul>
                      )}
                    </td>
                  )
                })}
              </tr>
            ) : null}
          </tbody>
        </table>
      </div>
    </>
  )
}

function FieldText({ field }: { field: ContratCompareField | null }) {
  const { t } = useTranslation()
  if (!field) return <span className="muted">—</span>
  return (
    <span title={field.description || undefined}>
      <span className="mono">{field.type}</span>
      {field.format ? <span className="mono muted"> ({field.format})</span> : null}
      {field.required ? <span className="small"> · {t('contratCompareRequired')}</span> : null}
    </span>
  )
}

function MethodDetail({
  spaceId,
  branchId,
  keys,
  reference,
  contracts,
  method,
  onlyGaps,
  onBack,
}: {
  spaceId: string
  branchId: string
  keys: string[]
  reference: string
  contracts: ContratCompared[]
  method: string
  onlyGaps: boolean
  onBack: () => void
}) {
  const { t } = useTranslation()
  const detail = useQuery({
    queryKey: ['contratsCompare', spaceId, branchId, keys, reference, method],
    queryFn: () => api.compareContrats(spaceId, branchId, keys, reference, method),
  })
  const found = detail.data?.detail ?? null
  const canReadRaw = useSpaceCapabilities(spaceId).can('sources:read')
  const others = contracts.filter((c) => c.key !== reference && c.status === 'ok')
  const ref = contracts.find((c) => c.key === reference)!
  // Les écarts de champs de chaque contrat, toutes parties confondues : « les champs sont
  // pareils » se voit d'un coup d'œil (Gael, 18/12/2026).
  const gaps = (key: string) =>
    (found?.sections ?? []).reduce(
      (n, s) => n + s.fields.filter((f) => (f.others[key]?.state ?? 'same') !== 'same' && f.others[key]?.state !== 'minor').length,
      0,
    )
  return (
    <div className="stack">
      <div className="row">
        <button type="button" className="btn btn-sm" onClick={onBack}>
          {t('contratCompareBack')}
        </button>
        <h3 className="mono contrats-compare-method">{t('contratCompareDetailTitle', { method })}</h3>
      </div>
      <ErrorList messages={detail.error ? errorMessages(t, detail.error) : []} />
      {detail.isPending ? <span className="spinner" aria-label="…" /> : null}
      {found ? (
        <>
          <div className="row contrats-compare-gaps">
            {others.map((c) => {
              const count = gaps(c.key)
              return (
                <span key={c.key} className={`badge ${count === 0 ? 'badge-ok' : 'badge-warn'}`}>
                  {c.name} : {count === 0 ? t('contratCompareFieldsSame') : t('contratCompareFieldsGaps', { count })}
                </span>
              )
            })}
          </div>
          {found.sections.map((section, index) => (
            <DetailSection
              key={section.key}
              section={section}
              reference={ref}
              others={others}
              onlyGaps={onlyGaps}
              // La méthode dans le code (ticket 9ec29768), une fois, en tête des colonnes de la
              // première partie : répétée sous chaque partie, elle noierait les champs.
              code={index === 0 ? (found.code ?? {}) : {}}
              canReadRaw={canReadRaw}
            />
          ))}
        </>
      ) : null}
    </div>
  )
}

function DetailSection({
  section,
  reference,
  others,
  onlyGaps,
  code,
  canReadRaw,
}: {
  section: ContratCompareSection
  reference: ContratCompared
  others: ContratCompared[]
  onlyGaps: boolean
  code: Record<string, ContratCodeMethod>
  canReadRaw: boolean
}) {
  const { t } = useTranslation()
  const fields = onlyGaps
    ? section.fields.filter((f) => others.some((c) => !['same', 'minor'].includes(f.others[c.key]?.state ?? 'same')))
    : section.fields
  const title = t(`contratCompareSection.${section.kind}`, { name: section.name })
  return (
    <section className="stack stack-tight" aria-label={title}>
      <h4 className="contrats-compare-section">{title}</h4>
      {section.truncated ? <p className="muted small">{t('contratCompareTruncated')}</p> : null}
      <div className="contrats-compare-scroll">
        <table className="table contrats-compare-table">
          <thead>
            <tr>
              <th>{t('contratCompareField')}</th>
              <th>
                {reference.name}
                {!section.present.reference ? <span className="muted small"> · {t('contratCompareSectionAbsent')}</span> : null}
                {code[reference.key] ? <CodeMethodLinks method={code[reference.key]} canReadRaw={canReadRaw} /> : null}
              </th>
              {others.map((c) => (
                <th key={c.key}>
                  {c.name}
                  {!section.present[c.key] ? <span className="muted small"> · {t('contratCompareSectionAbsent')}</span> : null}
                  {code[c.key] ? <CodeMethodLinks method={code[c.key]} canReadRaw={canReadRaw} /> : null}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {fields.map((f) => (
              <tr key={f.key}>
                <td className="mono">{f.key === '$' ? t('contratCompareRootField') : (f.reference?.label ?? firstLabel(f.others) ?? f.key)}</td>
                <td>
                  <FieldText field={f.reference} />
                </td>
                {others.map((c) => {
                  const cell = f.others[c.key]
                  return (
                    <td key={c.key}>
                      <FieldText field={cell?.field ?? null} />
                      {cell?.state ? (
                        <>
                          {' '}
                          <span className={`badge ${FIELD_CLASS[cell.state]}`}>{t(`contratCompareFieldState.${cell.state}`)}</span>
                        </>
                      ) : null}
                    </td>
                  )
                })}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </section>
  )
}

function firstLabel(others: Record<string, { field: ContratCompareField | null }>): string | undefined {
  return Object.values(others).find((o) => o.field)?.field?.label
}
