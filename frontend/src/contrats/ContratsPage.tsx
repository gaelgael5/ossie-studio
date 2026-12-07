import { useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { Link, useNavigate } from 'react-router-dom'
import { api, sessionCapabilities } from '../apiClient'
import type { CartoObjectSummary, ContratFormat, ContratSummary } from '../apiClient'
import { errorMessages, translateError } from '../errors'
import { BusyButton } from '../components/BusyButton'
import { ErrorList } from '../components/ErrorList'
import { NoBranchNote } from '../components/NoBranchNote'
import { useSession } from '../hooks'
import { asciiLower, slugify } from '../slug'
import { useWorkspace } from '../workspace'
import { contratPath } from './paths'
import { ownerLabel, useCartoObjectIndex } from './ContractOwnerSection'

// Espace Contrats (epic « Contrats — espace Contrats et formats GraphQL / WSDL », ticket
// 872a2cd7). Gael : « l'upload des contrats doit se faire dans ce nouvel espace
// Contrats ». Les contrats en vignettes, sur le modèle de l'écran Objets de la
// Cartographie : nom, clé, format, versions (déposées / marquées depuis raw), documents,
// versions signalées. Filtres : recherche, format, domaine. « + Nouveau contrat » : clé, nom,
// format, domaine (Gael, 07/12/2026 : domaines propres aux contrats, obligatoires).

export const CONTRAT_FORMATS: ContratFormat[] = ['openapi', 'graphql', 'wsdl', 'avro']

export function ContratsPage() {
  const { t } = useTranslation()
  const ws = useWorkspace()
  if (!ws.spaceId || !ws.branchId) {
    return (
      <main>
        {ws.spaceId ? <NoBranchNote spaceId={ws.spaceId} /> : <div className="empty-note">{t('noSpaceYet')}</div>}
      </main>
    )
  }
  return <ContratsScreen spaceId={ws.spaceId} branchId={ws.branchId} />
}

function ContratsScreen({ spaceId, branchId }: { spaceId: string; branchId: string }) {
  const { t } = useTranslation()
  const session = useSession()
  const editable = sessionCapabilities(session.data).includes('contrats:write')
  const [search, setSearch] = useState('')
  const [format, setFormat] = useState<ContratFormat | 'all'>('all')
  // Filtre par domaine (07/12/2026), en pastilles comme les formats ; '' : tous.
  const [domain, setDomain] = useState('')
  const [creating, setCreating] = useState(false)
  const list = useQuery({
    queryKey: ['contrats', spaceId, branchId],
    queryFn: () => api.listContrats(spaceId, branchId),
  })
  const contracts = list.data?.contracts ?? []
  const domains = list.data?.domains ?? []
  // Le propriétaire de chaque contrat, nommé d'après les objets de la cartographie (ticket 1ec36a9e).
  const owners = useCartoObjectIndex(spaceId, branchId).index
  const needle = asciiLower(search.trim())
  const shown = contracts
    .filter((c) => !needle || asciiLower(`${c.name} ${c.key}`).includes(needle))
    .filter((c) => format === 'all' || c.format === format)
    .filter((c) => !domain || c.domain === domain)
    .sort((a, b) => a.name.localeCompare(b.name, undefined, { sensitivity: 'base' }) || a.key.localeCompare(b.key))
  return (
    <main>
      <div className="row page-head">
        <h1 className="page-title">{t('contratsTitle')}</h1>
      </div>
      <p className="muted">{t('contratsIntro')}</p>
      <ErrorList messages={list.error ? errorMessages(t, list.error) : []} />
      {(list.data?.problems ?? []).length > 0 ? (
        <ul className="carto-model-warn">
          {list.data!.problems.map((p) => (
            <li key={`${p.path}-${p.code}`}>
              <span className="mono">{p.path}</span> — {translateError(t, { error: p.code, error_args: { detail: p.detail } })}
            </li>
          ))}
        </ul>
      ) : null}
      <div className="panel carto-filters carto-object-filters">
        <div className="carto-filter-row">
          <input
            type="search"
            className="input carto-object-search"
            aria-label={t('contratsSearch')}
            placeholder={t('contratsSearch')}
            value={search}
            onChange={(e) => setSearch(e.target.value)}
          />
          <div className="carto-filter-group" role="group" aria-label={t('contratFormat')}>
            {(['all', ...CONTRAT_FORMATS] as const).map((value) => (
              <button
                key={value}
                type="button"
                className={`curation-chip${format === value ? ' active' : ''}`}
                aria-pressed={format === value}
                onClick={() => setFormat(value)}
              >
                {value === 'all' ? t('contratsAllFormats') : t(`contratFormatLabel.${value}`)}
              </button>
            ))}
          </div>
          <span className="carto-object-count">{t('contratsCount', { count: contracts.length })}</span>
        </div>
        {domains.length > 0 ? (
          <div className="carto-filter-row">
            <div className="carto-filter-group" role="group" aria-label={t('contratDomain')}>
              {['', ...domains].map((value) => (
                <button
                  key={value || 'all'}
                  type="button"
                  className={`curation-chip${domain === value ? ' active' : ''}`}
                  aria-pressed={domain === value}
                  onClick={() => setDomain(value)}
                >
                  {value || t('contratsAllDomains')}
                </button>
              ))}
            </div>
          </div>
        ) : null}
      </div>
      {contracts.length > 0 && shown.length === 0 ? <p className="empty-note">{t('contratsNone')}</p> : null}
      {list.isSuccess && contracts.length === 0 && !editable ? (
        <p className="empty-note">{t('contratsEmpty')}</p>
      ) : null}
      <div className="carto-grid">
        {shown.map((c) => (
          <ContratCard key={c.key} contract={c} owners={owners} />
        ))}
        {editable ? (
          <div className="carto-card carto-card-add">
            <button type="button" className="carto-add-link" onClick={() => setCreating(true)}>
              {t('contratNew')}
            </button>
          </div>
        ) : null}
      </div>
      {creating ? (
        <CreateContratDialog
          spaceId={spaceId}
          branchId={branchId}
          domains={domains}
          initialDomain={domain}
          onClose={() => setCreating(false)}
        />
      ) : null}
    </main>
  )
}

function ContratCard({ contract, owners }: { contract: ContratSummary; owners: Map<string, CartoObjectSummary> }) {
  const { t } = useTranslation()
  return (
    <article className="carto-card carto-card-link carto-object-card">
      <Link to={contratPath(contract.key)} className="carto-card-cover" aria-label={contract.name} />
      <div className="carto-object-head">
        <h2 className="carto-card-title">{contract.name}</h2>
        {contract.state === 'created' ? <span className="badge carto-badge-new">{t('cartoNew')}</span> : null}
        {contract.state === 'modified' ? <span className="badge badge-warn">{t('cartoUnpublished')}</span> : null}
      </div>
      <div className="row">
        <span className="pill carto-key">{contract.key}</span>
        <span className="badge">{t(`contratFormatLabel.${contract.format}`)}</span>
        {contract.domain ? (
          <span className="badge" title={t('contratDomain')}>
            {contract.domain}
          </span>
        ) : null}
      </div>
      <div className="carto-chips">
        <span className="carto-prop-chip">{t('contratVersionsDeposited', { count: contract.versions_deposited })}</span>
        <span className="carto-prop-chip">{t('contratVersionsRaw', { count: contract.versions_raw })}</span>
        <span className="carto-prop-chip">{t('contratDocumentsCount', { count: contract.documents })}</span>
        {contract.flow_count ? (
          <span className="carto-prop-chip">{t('contratFlowsCount', { count: contract.flow_count })}</span>
        ) : null}
        {contract.versions_signaled > 0 ? (
          <span className="carto-prop-chip carto-chip-warn">
            {t('contratVersionsSignaled', { count: contract.versions_signaled })}
          </span>
        ) : null}
      </div>
      {contract.owner ? (
        <p className="muted small">{t('contratOwnerChip', { owner: ownerLabel(contract.owner, owners.get(contract.owner)) })}</p>
      ) : null}
      {contract.tags && contract.tags.length > 0 ? (
        <div className="raw-badges" aria-label={t('contratTags')}>
          {contract.tags.map((tag) => (
            <span key={tag} className="raw-tag">
              {tag}
            </span>
          ))}
        </div>
      ) : null}
      {contract.problems.length > contract.versions_signaled ? (
        <p className="carto-model-warn">{t('cartoModelProblems', { count: contract.problems.length })}</p>
      ) : null}
    </article>
  )
}

/** La clé proposée d'après le nom : `CTR-<NOM>`, le slug du nom en majuscules (règle
 * unique des slugs, bug e5f34151 : « Cœur » donne `CTR-COEUR`). Vide si le nom n'a ni
 * lettre ni chiffre. */
export function suggestedContratKey(name: string): string {
  const slug = slugify(name)
  return slug ? `CTR-${slug.toUpperCase()}` : ''
}

function CreateContratDialog({
  spaceId,
  branchId,
  domains,
  initialDomain,
  onClose,
}: {
  spaceId: string
  branchId: string
  /** Les domaines déjà présents, proposés à la saisie. */
  domains: string[]
  /** Le domaine filtré dans la liste : proposé d'office. */
  initialDomain: string
  onClose: () => void
}) {
  const { t } = useTranslation()
  const navigate = useNavigate()
  const queryClient = useQueryClient()
  const [name, setName] = useState('')
  const [key, setKey] = useState('')
  const [keyTouched, setKeyTouched] = useState(false)
  const [format, setFormat] = useState<ContratFormat>('openapi')
  // Domaine obligatoire, saisi librement : le serveur le slugifie comme ici (même règle).
  const [domain, setDomain] = useState(initialDomain)
  const domainSlug = slugify(domain)
  const shownKey = keyTouched ? key : suggestedContratKey(name)
  const create = useMutation({
    mutationFn: () =>
      api.createContrat(spaceId, branchId, { key: shownKey.trim(), name: name.trim(), format, domain: domainSlug }),
    onSuccess: async (created) => {
      await Promise.all(['contrats', 'draft', 'draftChanges'].map((k) => queryClient.invalidateQueries({ queryKey: [k] })))
      navigate(contratPath(created.key))
    },
  })
  return (
    <div className="modal-backdrop">
      <form
        role="dialog"
        aria-modal="true"
        aria-label={t('contratNewTitle')}
        className="panel modal-panel stack"
        onSubmit={(e) => {
          e.preventDefault()
          create.mutate()
        }}
      >
        <h2>{t('contratNewTitle')}</h2>
        <label className="field">
          <span>{t('contratName')}</span>
          <input className="input" value={name} onChange={(e) => setName(e.target.value)} autoFocus />
        </label>
        <label className="field">
          <span>{t('contratKey')}</span>
          <input
            className="input mono"
            aria-label={t('contratKey')}
            value={shownKey}
            onChange={(e) => {
              setKeyTouched(true)
              setKey(e.target.value.toUpperCase())
            }}
          />
          <span className="muted small">{t('contratKeyHelp')}</span>
        </label>
        <label className="field">
          <span>{t('contratFormat')}</span>
          <select className="input" value={format} onChange={(e) => setFormat(e.target.value as ContratFormat)}>
            {CONTRAT_FORMATS.map((f) => (
              <option key={f} value={f}>
                {t(`contratFormatLabel.${f}`)}
              </option>
            ))}
          </select>
        </label>
        <label className="field">
          <span>{t('contratDomain')}</span>
          <input
            className="input"
            aria-label={t('contratDomain')}
            list="contrat-domains"
            value={domain}
            onChange={(e) => setDomain(e.target.value)}
          />
          <datalist id="contrat-domains">
            {domains.map((d) => (
              <option key={d} value={d} />
            ))}
          </datalist>
          <span className="muted small">
            {domainSlug ? t('contratDomainHelp', { domain: domainSlug }) : t('contratDomainRequired')}
          </span>
        </label>
        <ErrorList messages={create.error ? errorMessages(t, create.error) : []} />
        <div className="row modal-foot">
          <button type="button" className="btn" onClick={onClose}>
            {t('cancelEdit')}
          </button>
          <BusyButton
            type="submit"
            className="btn btn-primary"
            busy={create.isPending}
            busyText={t('contratCreating')}
            disabled={!name.trim() || !shownKey.trim() || !domainSlug}
          >
            {t('contratCreate')}
          </BusyButton>
        </div>
      </form>
    </div>
  )
}
