import { Suspense, useEffect, useRef, useState, type KeyboardEvent, type MouseEvent } from 'react'
import { useMutation, useQuery } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { Link, useLocation, useNavigate, useParams, useSearchParams } from 'react-router'
import { api } from '../apiClient'
import { BranchDownloadLink } from '../components/BranchDownloadLink'
import { UnsavedProvider } from '../referentiels/unsaved'
import type {
  ContractView,
  ContratDetail,
  ContratDocumentItem,
  ContratProblem,
  ContratVersionAnalysis,
  ContratVersionItem,
} from '../apiClient'
import { errorMessages, translateError } from '../errors'
import { BusyButton } from '../components/BusyButton'
import { CodeViewer, codeLanguageOf } from '../components/CodeViewer'
import { ErrorList } from '../components/ErrorList'
import { IconButton } from '../components/IconButton'
import { NoBranchNote } from '../components/NoBranchNote'
import { NoSpaceNote } from '../components/NoSpaceNote'
import { OriginBack, useOrigin } from '../navigation/origin'
import { ContractReadableView } from '../pages/RawContractPage'
import { GraphqlReadableView } from './GraphqlReadableView'
import { AvroReadableView } from './AvroReadableView'
import { WsdlReadableView } from './WsdlReadableView'
import { lazyChunk } from '../lazyChunk'
import { useWorkspace } from '../workspace'
import { useOpenedDocument } from '../search/recents'
import { cartoObjectPath } from '../cartographie/ObjectsTab'
import { CONTRAT_DOCUMENT_PARAM, CONTRAT_VERSION_PARAM, CONTRATS_PATH, contratDomainPath, contratPath } from './paths'
import { useAddressChoice } from './addressChoice'
import { PickRawContractDialog } from './PickRawContractDialog'
import { ContractPaste } from './ContractPaste'
import { ContractDropZone, type PickedFile } from './ContractDropZone'
import { ATTACHMENT_MAX_BYTES, ContratDocumentView, useInvalidateContrats as useInvalidate } from './ContratDocumentView'
import { ContractTagsSection } from './ContractTagsSection'
import { ContractDomainSection } from './ContractDomainSection'
import { ContractOwnerSection } from './ContractOwnerSection'
import { ContractDescriptionSection } from './ContractDescriptionSection'
import { ContractDiffusionSection } from './ContractDiffusionSection'
import { UrlVersionDialog } from './UrlVersionDialog'
import { RefreshUrlVersion, UrlOrigin } from './UrlVersionParts'
import { SchemasSection, scrollToSchemas } from './SchemasSection'
import { FilesSpecSections } from './FilesSpecSections'
import { MessagesSpecSections } from './MessagesContract'
import { useSpaceCapabilities } from '../spaceCapabilities'
import { CodeOperationLinks, CodeOriginHeader } from './CodeOrigin'

// Fiche d'un contrat (ticket 872a2cd7) : ses versions (déposées, ou marquées depuis raw
// avec leur source et leur chemin), « Déposer une version » sur le modèle de l'onglet
// « Contrats » d'une source OpenAPI (analyse avant enregistrement, nom proposé et
// modifiable, confirmation de remplacement, Remplacer / Télécharger / Retirer), sans
// collecte ; l'affichage d'une version (« lecture facile » pour OpenAPI, texte brut pour
// GraphQL et WSDL) ; ses documents, rédigés avec l'éditeur BlockNote ou marqués depuis
// raw (lecture seule).

export function ContratPage() {
  const ws = useWorkspace()
  const { key = '' } = useParams()
  if (!ws.spaceId || !ws.branchId) {
    return (
      <main>
        {ws.spaceId ? <NoBranchNote spaceId={ws.spaceId} /> : <NoSpaceNote />}
      </main>
    )
  }
  // La garde de sortie (ticket C12) : la rédaction d'un document du contrat s'y déclare.
  return (
    <UnsavedProvider>
      <ContratScreen key={key} spaceId={ws.spaceId} branchId={ws.branchId} contratKey={key} />
    </UnsavedProvider>
  )
}

function problemText(t: ReturnType<typeof useTranslation>['t'], p: ContratProblem): string {
  return translateError(t, { error: p.code, error_args: { detail: p.detail } })
}

function ContratScreen({ spaceId, branchId, contratKey }: { spaceId: string; branchId: string; contratKey: string }) {
  const { t } = useTranslation()
  const editable = useSpaceCapabilities(spaceId).can('contrats:write')
  const navigate = useNavigate()
  const invalidate = useInvalidate()
  // Ouvert depuis un autre écran (Documentation, thème) : on y revient (ticket 0a5b6031).
  const origin = useOrigin()
  // `?document=<clé>` ouvre ce document (« Employé dans » d'une définition, ticket c56a976a).
  // `?version=<référence>` ouvre cette version (« Afficher la dernière version » du menu
  // d'une vignette, Gael, 17/12/2026) et l'amène à l'écran. Un lien suivi sans quitter la
  // fiche les rouvre aussi (ticket G6).
  const [searchParams] = useSearchParams()
  const navigation = useLocation().key
  const openedVersion = searchParams.get(CONTRAT_VERSION_PARAM)
  const [shownVersion, setShownVersion] = useAddressChoice(CONTRAT_VERSION_PARAM)
  const [shownDocument, setShownDocument] = useAddressChoice(CONTRAT_DOCUMENT_PARAM)
  // `url` : fichier récupéré après « Ouvrir » sur un contrat protégé (ticket 88b24cc4).
  const [depositing, setDepositing] = useState<{ name: string | null; file?: PickedFile; url?: string } | null>(null)
  const [addingUrl, setAddingUrl] = useState(false)
  const [pickingRaw, setPickingRaw] = useState(false)
  const [addingDocument, setAddingDocument] = useState(false)
  const [renaming, setRenaming] = useState<string | null>(null)
  const [confirmDelete, setConfirmDelete] = useState(false)
  const contract = useQuery({
    queryKey: ['contrat', spaceId, branchId, contratKey],
    queryFn: () => api.getContrat(spaceId, branchId, contratKey),
  })
  const rename = useMutation({
    mutationFn: (name: string) => api.renameContrat(spaceId, branchId, contratKey, name),
    onSuccess: async () => {
      setRenaming(null)
      await invalidate()
    },
  })
  const remove = useMutation({
    mutationFn: () => api.deleteContrat(spaceId, branchId, contratKey),
    onSuccess: async () => {
      await invalidate()
      // Contrat supprimé : retour à son domaine (Gael, 07/12/2026), d'où on l'a ouvert.
      navigate(origin?.to ?? (contract.data?.domain ? contratDomainPath(contract.data.domain) : CONTRATS_PATH))
    },
  })
  const data = contract.data
  useOpenedDocument(
    spaceId,
    data ? { documentType: 'contrat', name: data.name || contratKey, url: contratPath(contratKey) } : null,
  )
  const contractProblems = (data?.problems ?? []).filter((p) => !p.field)
  return (
    <main>
      <OriginBack />
      <div className="breadcrumb">
        <Link to={CONTRATS_PATH}>{t('contratsTitle')}</Link> ›{' '}
        {/* Le domaine dans le fil d'Ariane (Gael, 07/12/2026) : on revient à lui. */}
        {data?.domain ? (
          <>
            <Link to={contratDomainPath(data.domain)}>{data.domain_label ?? data.domain}</Link> ›{' '}
          </>
        ) : null}
        {data?.name ?? contratKey}
      </div>
      <ErrorList messages={contract.error ? errorMessages(t, contract.error) : []} />
      {data ? (
        <>
          <div className="row page-head">
            {renaming !== null ? (
              <form
                className="row"
                onSubmit={(e) => {
                  e.preventDefault()
                  rename.mutate(renaming)
                }}
              >
                <input
                  className="input"
                  aria-label={t('contratName')}
                  value={renaming}
                  onChange={(e) => setRenaming(e.target.value)}
                  autoFocus
                />
                <BusyButton type="submit" className="btn btn-primary btn-sm" busy={rename.isPending} busyText={t('contratSaving')}>
                  {t('save')}
                </BusyButton>
                <button type="button" className="btn btn-sm" onClick={() => setRenaming(null)}>
                  {t('cancelEdit')}
                </button>
              </form>
            ) : (
              <h1 className="page-title">{data.name}</h1>
            )}
            <span className="pill carto-key">{data.key}</span>
            <span className="badge">{t(`contratFormatLabel.${data.format}`)}</span>
            {editable && renaming === null ? (
              <span className="row">
                <button type="button" className="btn btn-sm" onClick={() => setRenaming(data.name)}>
                  {t('contratRename')}
                </button>
                {confirmDelete ? (
                  <>
                    <span className="muted small">{t('contratDeleteConfirm')}</span>
                    <BusyButton
                      type="button"
                      className="btn btn-sm btn-danger"
                      busy={remove.isPending}
                      busyText={t('contratDeleting')}
                      onClick={() => remove.mutate()}
                    >
                      {t('contratDelete')}
                    </BusyButton>
                    <button type="button" className="btn btn-sm" onClick={() => setConfirmDelete(false)}>
                      {t('cancelEdit')}
                    </button>
                  </>
                ) : (
                  <button type="button" className="btn btn-sm" onClick={() => setConfirmDelete(true)}>
                    {t('contratDelete')}
                  </button>
                )}
              </span>
            ) : null}
          </div>
          <ErrorList messages={[...(rename.error ? errorMessages(t, rename.error) : []), ...(remove.error ? errorMessages(t, remove.error) : [])]} />
          {contractProblems.length > 0 ? (
            <ul className="carto-model-warn">
              {contractProblems.map((p) => (
                <li key={`${p.code}-${p.detail}`}>{problemText(t, p)}</li>
              ))}
            </ul>
          ) : null}
          <ContractDescriptionSection spaceId={spaceId} branchId={branchId} contract={data} editable={editable} />
          <ContractDomainSection spaceId={spaceId} branchId={branchId} contract={data} editable={editable} />
          <ContractOwnerSection spaceId={spaceId} branchId={branchId} contract={data} editable={editable} />
          <ContractTagsSection spaceId={spaceId} branchId={branchId} contract={data} editable={editable} />
          {/* Lien public (ticket a5207031) : seulement pour un format qui a son rendu. */}
          {data.shareable ? <ContractDiffusionSection spaceId={spaceId} branchId={branchId} contract={data} /> : null}
          {data.format === 'fichiers' ? (
            // Contrat de fichiers (ticket c568a195) : le corps décrit des fichiers, écrits
            // dans Ossie ; ni dépôt, ni version marquée depuis raw, ni schéma d'opération.
            <FilesSpecSections spaceId={spaceId} branchId={branchId} contract={data} editable={editable} chosen={shownVersion} onChoose={setShownVersion} />
          ) : data.format === 'messages' ? (
            // Contrat de messages (ticket 49e90b62) : écrit dans Ossie comme un contrat de
            // fichiers ; le corps décrit la technologie, les canaux et leurs messages.
            <MessagesSpecSections spaceId={spaceId} branchId={branchId} contract={data} editable={editable} chosen={shownVersion} onChoose={setShownVersion} />
          ) : (
            <>
              <VersionsSection
                spaceId={spaceId}
                branchId={branchId}
                contract={data}
                editable={editable}
                shown={shownVersion}
                onShow={setShownVersion}
                onDeposit={(name) => setDepositing({ name })}
                onDropFile={(file) => setDepositing({ name: null, file })}
                onPickRaw={() => setPickingRaw(true)}
                onAddUrl={() => setAddingUrl(true)}
              />
              {shownVersion ? (
                <VersionView
                  spaceId={spaceId}
                  branchId={branchId}
                  contract={data}
                  name={shownVersion}
                  reveal={shownVersion === openedVersion}
                  revealOn={navigation}
                />
              ) : null}
              <SchemasSection spaceId={spaceId} branchId={branchId} contract={data} editable={editable} />
            </>
          )}
          <FlowsSection contract={data} />
          <DocumentsSection
            spaceId={spaceId}
            branchId={branchId}
            contract={data}
            editable={editable}
            shown={shownDocument}
            onShow={setShownDocument}
            onAdd={() => setAddingDocument(true)}
          />
          {shownDocument ? (
            <ContratDocumentView
              spaceId={spaceId}
              branchId={branchId}
              contractKey={data.key}
              documentKey={shownDocument}
              editable={editable}
            />
          ) : null}
          {pickingRaw ? (
            <PickRawContractDialog
              spaceId={spaceId}
              branchId={branchId}
              contract={data}
              onClose={() => setPickingRaw(false)}
              onDone={(name) => {
                setPickingRaw(false)
                setShownVersion(name)
              }}
            />
          ) : null}
          {depositing ? (
            <DepositDialog
              spaceId={spaceId}
              branchId={branchId}
              contract={data}
              replacing={depositing.name}
              initialFile={depositing.file}
              url={depositing.url}
              onClose={() => setDepositing(null)}
              onDone={(name) => {
                setDepositing(null)
                setShownVersion(name)
              }}
            />
          ) : null}
          {addingUrl ? (
            <UrlVersionDialog
              spaceId={spaceId}
              branchId={branchId}
              contract={data}
              onClose={() => setAddingUrl(false)}
              onDone={(name) => {
                setAddingUrl(false)
                setShownVersion(name)
              }}
              onProtectedFile={(url, file) => {
                setAddingUrl(false)
                setDepositing({ name: null, file, url })
              }}
            />
          ) : null}
          {addingDocument ? (
            <AddDocumentDialog
              spaceId={spaceId}
              branchId={branchId}
              contract={data}
              onClose={() => setAddingDocument(false)}
              onDone={(key) => {
                setAddingDocument(false)
                setShownDocument(key)
              }}
            />
          ) : null}
        </>
      ) : null}
    </main>
  )
}

function VersionsSection({
  spaceId,
  branchId,
  contract,
  editable,
  shown,
  onShow,
  onDeposit,
  onDropFile,
  onPickRaw,
  onAddUrl,
}: {
  spaceId: string
  branchId: string
  contract: ContratDetail
  editable: boolean
  shown: string | null
  onShow: (name: string | null) => void
  onDeposit: (replacing: string | null) => void
  /** Fichier déposé sur la fiche (ticket ac698745) : la fenêtre de dépôt s'ouvre avec lui. */
  onDropFile: (file: PickedFile) => void
  /** « Choisir dans les raws » : une version qui renvoie à un contrat collecté. */
  onPickRaw: () => void
  /** « Ajouter par URL » (ticket 88b24cc4). */
  onAddUrl: () => void
}) {
  const { t } = useTranslation()
  const invalidate = useInvalidate()
  const remove = useMutation({
    mutationFn: (name: string) => api.removeContratVersion(spaceId, branchId, contract.key, name),
    onSuccess: async (_data, name) => {
      if (shown === name) onShow(null)
      await invalidate()
    },
  })
  // « Migrer dans l'espace Contrats » (ticket 8557af9d) : la version marquée depuis raw
  // devient une version déposée ; la source peut alors disparaître sans bloquer.
  const migrate = useMutation({
    mutationFn: (name: string) => api.migrateContratVersion(spaceId, branchId, contract.key, name),
    onSuccess: invalidate,
  })
  return (
    <section className="panel stack stack-tight" aria-label={t('contratVersions')}>
      <div className="row">
        <p className="panel-label">{t('contratVersions')}</p>
        {editable ? (
          <>
            <button type="button" className="btn btn-sm btn-primary" onClick={() => onDeposit(null)}>
              {t('contratDepositVersion')}
            </button>
            <button type="button" className="btn btn-sm" onClick={onPickRaw}>
              {t('contratPickRaw')}
            </button>
            <button type="button" className="btn btn-sm" onClick={onAddUrl}>
              {t('contratUrlAddButton')}
            </button>
          </>
        ) : null}
      </div>
      {editable ? <ContractDropZone onFile={onDropFile} /> : null}
      <ErrorList messages={[remove.error, migrate.error].flatMap((e) => (e ? errorMessages(t, e) : []))} />
      {contract.versions.length === 0 ? <p className="muted">{t('contratNoVersion')}</p> : null}
      {contract.versions.length > 0 ? (
        <div className="table-wrap">
          <table className="table">
            <thead>
              <tr>
                <th>{t('contratVersion')}</th>
                <th>{t('contratOrigin')}</th>
                <th>{t('contratVersionActions')}</th>
              </tr>
            </thead>
            <tbody>
              {contract.versions.map((v) => (
                <VersionRow
                  key={v.name}
                  spaceId={spaceId}
                  branchId={branchId}
                  contractKey={contract.key}
                  version={v}
                  views={contract.views ?? []}
                  onViewChanged={(name) => {
                    // La référence change avec la vue : une version ouverte se referme.
                    if (shown === name) onShow(null)
                  }}
                  shown={shown === v.name}
                  downloadUrl={api.contratVersionDownloadUrl(spaceId, branchId, contract.key, v.name)}
                  pdfUrl={
                    // Diffusion d'un contrat d'API (ticket 4fe25600) : le PDF de chaque version
                    // qui se lit ; une version indisponible ou signalée n'en propose pas.
                    contract.shareable && v.available && v.problems.length === 0
                      ? api.contratVersionPdfUrl(spaceId, branchId, contract.key, v.name)
                      : null
                  }
                  editable={editable}
                  removing={remove.isPending && remove.variables === v.name}
                  onShow={() => onShow(shown === v.name ? null : v.name)}
                  onReplace={() => onDeposit(v.name)}
                  onRemove={() => remove.mutate(v.name)}
                  migrating={migrate.isPending && migrate.variables === v.name}
                  onMigrate={() => migrate.mutate(v.name)}
                />
              ))}
            </tbody>
          </table>
        </div>
      ) : null}
    </section>
  )
}

function VersionRow({
  spaceId,
  branchId,
  contractKey,
  version,
  views,
  onViewChanged,
  shown,
  downloadUrl,
  pdfUrl,
  editable,
  removing,
  onShow,
  onReplace,
  onRemove,
  migrating,
  onMigrate,
}: {
  spaceId: string
  branchId: string
  contractKey: string
  version: ContratVersionItem
  /** Les vues du format du contrat (ticket 9cfc2116). */
  views: ContractView[]
  onViewChanged: (name: string) => void
  shown: boolean
  downloadUrl: string
  /** Le PDF de la version (null : pas de PDF pour elle). */
  pdfUrl: string | null
  editable: boolean
  removing: boolean
  onShow: () => void
  onReplace: () => void
  onRemove: () => void
  migrating: boolean
  onMigrate: () => void
}) {
  const { t } = useTranslation()
  const [confirming, setConfirming] = useState(false)
  const [choosingView, setChoosingView] = useState(false)
  return (
    <tr {...clickableRow(version.available, shown, onShow)}>
      <td>
        <span className="mono">{version.version ?? version.name}</span>
        {/* Gael (ticket 9cfc2116) : la vue se voit dans la liste des versions ; une version
            sans vue n'en montre pas. */}
        {version.view ? (
          <>
            {' '}
            <span className="badge" title={t('contratViewBadgeTitle')}>
              {version.view_label || version.view}
            </span>
          </>
        ) : null}
        {choosingView ? (
          <VersionViewEditor
            spaceId={spaceId}
            branchId={branchId}
            contractKey={contractKey}
            version={version}
            views={views}
            onDone={(changed) => {
              setChoosingView(false)
              if (changed) onViewChanged(version.name)
            }}
          />
        ) : null}
      </td>
      <td>
        {version.url ? (
          <UrlOrigin spaceId={spaceId} branchId={branchId} contractKey={contractKey} version={version} />
        ) : version.origin === 'deposited' ? (
          t('contratOriginDeposited')
        ) : version.origin === 'written' ? (
          t('contratVersionOriginWritten')
        ) : (
          <span>
            {t('contratOriginRaw')} <span className="mono small">{version.source}</span> ·{' '}
            <span className="mono small">{version.path}</span>
          </span>
        )}
        {version.original ? (
          <div className="muted small">{t('contratSwaggerOriginal', { file: version.original })}</div>
        ) : null}
        {version.problems.map((p) => (
          <div key={p.code} className="carto-model-warn small">
            {problemText(t, p)}
          </div>
        ))}
      </td>
      <td>
        <span className="row">
          {version.available ? (
            <BranchDownloadLink className="btn btn-sm" path={downloadUrl}>
              {t('contratDownload')}
            </BranchDownloadLink>
          ) : null}
          {pdfUrl ? (
            <BranchDownloadLink
              className="btn btn-sm"
              path={pdfUrl}
              aria-label={t('contratVersionPdfLabel', { name: version.name })}
            >
              {t('contratVersionPdf')}
            </BranchDownloadLink>
          ) : null}
          {editable && version.origin === 'deposited' ? (
            <button type="button" className="btn btn-sm" onClick={onReplace}>
              {t('contratReplace')}
            </button>
          ) : null}
          {editable && version.url ? (
            <RefreshUrlVersion spaceId={spaceId} branchId={branchId} contractKey={contractKey} version={version} onDepositFile={onReplace} />
          ) : null}
          {editable && !choosingView && (views.length > 0 || version.view) ? (
            <button type="button" className="btn btn-sm" onClick={() => setChoosingView(true)}>
              {t('contratViewChange')}
            </button>
          ) : null}
          {editable && version.origin === 'raw' ? (
            <BusyButton type="button" className="btn btn-sm" busy={migrating} busyText={t('contratMigrating')} onClick={onMigrate}>
              {t('contratMigrate')}
            </BusyButton>
          ) : null}
          {editable ? (
            confirming ? (
              <>
                <BusyButton type="button" className="btn btn-sm btn-danger" busy={removing} busyText={t('contratDeleting')} onClick={onRemove}>
                  {t('contratRemoveConfirm')}
                </BusyButton>
                <button type="button" className="btn btn-sm" onClick={() => setConfirming(false)}>
                  {t('cancelEdit')}
                </button>
              </>
            ) : (
              <button type="button" className="btn btn-sm" onClick={() => setConfirming(true)}>
                {t('contratRemove')}
              </button>
            )
          ) : null}
        </span>
      </td>
    </tr>
  )
}

/** Corriger la vue d'une version (Gael, ticket 9cfc2116 : « si on se trompe on a le droit
 * de corriger ça dans l'édition du contrat »). Mêmes contrôles qu'à l'exposition, faits par
 * le serveur : vue du format, couple (nom, vue) libre. */
function VersionViewEditor({
  spaceId,
  branchId,
  contractKey,
  version,
  views,
  onDone,
}: {
  spaceId: string
  branchId: string
  contractKey: string
  version: ContratVersionItem
  views: ContractView[]
  onDone: (changed: boolean) => void
}) {
  const { t } = useTranslation()
  const invalidate = useInvalidate()
  const [view, setView] = useState(version.view ?? '')
  // Une vue retirée des Réglages depuis reste choisie, pour que la personne la voie.
  const gone = version.view && !views.some((v) => v.key === version.view) ? version.view : ''
  const save = useMutation({
    mutationFn: () => api.setContratVersionView(spaceId, branchId, contractKey, version.name, view),
    onSuccess: async () => {
      await invalidate()
      onDone(true)
    },
  })
  return (
    <div className="stack stack-tight">
      <label className="field">
        <span>{t('contratViewField', { name: version.version ?? version.name })}</span>
        <select className="input" value={view} onChange={(e) => setView(e.target.value)}>
          <option value="">{t('contratViewNone')}</option>
          {gone ? <option value={gone}>{t('contratViewGone', { view: gone })}</option> : null}
          {views.map((v) => (
            <option key={v.key} value={v.key}>
              {v.label}
            </option>
          ))}
        </select>
      </label>
      <ErrorList messages={save.error ? errorMessages(t, save.error) : []} />
      <span className="row">
        <BusyButton
          type="button"
          className="btn btn-sm btn-primary"
          busy={save.isPending}
          busyText={t('refSaveBusy')}
          disabled={view === (version.view ?? '')}
          onClick={() => save.mutate()}
        >
          {t('refSave')}
        </BusyButton>
        <button type="button" className="btn btn-sm" onClick={() => onDone(false)}>
          {t('cancelEdit')}
        </button>
      </span>
    </div>
  )
}

/** Ligne de version ou de document : toute la ligne ouvre (ou referme) sa vue, au clic
 * ou à Entrée — pas de bouton « Afficher » (Gael, 10/12/2026 ; convention des lignes
 * cliquables). Un clic sur un bouton ou un lien de la ligne (Télécharger, Retirer, adresse
 * d'origine…) fait son action à lui, sans ouvrir la vue.
 * Une version ou un document absent (disparu de raw) ne s'ouvre pas : ligne inerte. */
function clickableRow(available: boolean, shown: boolean, toggle: () => void) {
  if (!available) return {}
  return {
    className: `row-clickable${shown ? ' selected' : ''}`,
    tabIndex: 0,
    'aria-expanded': shown,
    onClick: (e: MouseEvent<HTMLTableRowElement>) => {
      if ((e.target as HTMLElement).closest('a, button, input, select, textarea, label')) return
      toggle()
    },
    onKeyDown: (e: KeyboardEvent<HTMLTableRowElement>) => {
      if (e.key === 'Enter' && e.target === e.currentTarget) toggle()
    },
  }
}

// Swagger UI pèse plusieurs centaines de Ko : il n'est chargé qu'à l'ouverture de son onglet.
const SwaggerView = lazyChunk(() => import('./SwaggerView'))

function VersionView({
  spaceId,
  branchId,
  contract,
  name,
  reveal = false,
  revealOn,
}: {
  spaceId: string
  branchId: string
  contract: ContratDetail
  name: string
  /** Ouverte par l'adresse (`?version=`) : amenée à l'écran à son arrivée. */
  reveal?: boolean
  /** La navigation en cours : un lien suivi sans quitter la fiche l'amène à l'écran aussi. */
  revealOn?: string
}) {
  const { t } = useTranslation()
  const contractKey = contract.key
  const box = useRef<HTMLElement>(null)
  useEffect(() => {
    if (reveal) box.current?.scrollIntoView?.({ block: 'start' })
    // À l'arrivée et à chaque navigation seulement : changer de version par un clic ne
    // fait pas défiler la page.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [revealOn])
  // Une opération qui a des schémas complémentaires l'indique, avec un lien (ticket 91d29a37).
  const schemaCount = (operation: string) => (contract.schemas ?? []).filter((s) => s.operation === operation).length
  const [tab, setTab] = useState<'readable' | 'swagger' | 'text'>('readable')
  const version = useQuery({
    queryKey: ['contrat-version', spaceId, branchId, contractKey, name],
    queryFn: () => api.getContratVersion(spaceId, branchId, contractKey, name),
  })
  const data = version.data
  const readable = data?.readable ?? null
  // Lecture facile servie par le serveur pour GraphQL et WSDL (tickets 9a218c2b et 48c488ed) ;
  // un fichier qui ne se lit pas garde l'onglet « Lecture facile », qui le dit.
  const view = data?.view ?? null
  const unreadable = data?.readable_error ?? null
  const hasReadable = Boolean(readable || view || unreadable)
  // La vue Swagger standard, à côté de la lecture facile, pour les versions OpenAPI seulement ;
  // un fichier illisible l'a aussi : Swagger UI dit lui-même ce qui ne va pas.
  const hasSwagger = data?.format === 'openapi'
  const showSwagger = hasSwagger && tab === 'swagger'
  const showText = (!hasReadable && !showSwagger) || tab === 'text'
  const schemasLink = (operation: string) =>
    schemaCount(operation) > 0 ? (
      <button type="button" className="btn btn-sm" onClick={() => scrollToSchemas(operation)}>
        {t('contratSchemaSee', { count: schemaCount(operation) })}
      </button>
    ) : null
  // Contrat reconstruit depuis le code (ticket 9ec29768) : la méthode de chaque opération, son
  // fichier à la ligne dans la forge et sa classe dans l'explorateur raw (avec `sources:read`).
  const canReadRaw = useSpaceCapabilities(spaceId).can('sources:read')
  const code = data?.code ?? null
  const operationExtra = (operation: string) => {
    const op = code?.operations[operation]
    const schemas = schemasLink(operation)
    if (!op || !code) return schemas
    return (
      <>
        <CodeOperationLinks op={op} code={code} canReadRaw={canReadRaw} />
        {schemas}
      </>
    )
  }
  return (
    <section ref={box} className="panel oas" aria-label={t('contratVersionView', { name })}>
      <div className="row">
        <p className="panel-label">{t('contratVersionView', { name })}</p>
        {data ? (
          <BranchDownloadLink className="btn btn-sm" path={api.contratVersionDownloadUrl(spaceId, branchId, contractKey, name)}>
            {t('contratDownload')}
          </BranchDownloadLink>
        ) : null}
      </div>
      <ErrorList messages={version.error ? errorMessages(t, version.error) : []} />
      {code ? <CodeOriginHeader code={code} canReadRaw={canReadRaw} /> : null}
      {data ? (
        <>
          {hasReadable || hasSwagger ? (
            <div className="tabs" role="tablist">
              {hasReadable ? (
                <button
                  type="button"
                  role="tab"
                  aria-selected={!showText && !showSwagger}
                  className={`tab${!showText && !showSwagger ? ' active' : ''}`}
                  onClick={() => setTab('readable')}
                >
                  {t('rawContract.tabReadable')}
                </button>
              ) : null}
              {hasSwagger ? (
                <button
                  type="button"
                  role="tab"
                  aria-selected={showSwagger}
                  className={`tab${showSwagger ? ' active' : ''}`}
                  onClick={() => setTab('swagger')}
                >
                  {t('contratSwagger')}
                </button>
              ) : null}
              <button
                type="button"
                role="tab"
                aria-selected={showText}
                className={`tab${showText ? ' active' : ''}`}
                onClick={() => setTab('text')}
              >
                {t('contratRawText')}
              </button>
            </div>
          ) : null}
          {showText ? (
            <CodeViewer value={data.text} label={`${contractKey} ${name}`} maxHeight={760} language={codeLanguageOf(name)} />
          ) : showSwagger ? (
            <Suspense fallback={<p className="muted">{t('loading')}</p>}>
              <SwaggerView key={name} spec={data.text} />
            </Suspense>
          ) : readable ? (
            <ContractReadableView
              view={readable}
              onOpenObject={() => undefined}
              schemaCount={schemaCount}
              operationExtra={operationExtra}
            />
          ) : view?.kind === 'graphql' ? (
            <GraphqlReadableView view={view} operationExtra={schemasLink} />
          ) : view?.kind === 'wsdl' ? (
            <WsdlReadableView view={view} operationExtra={schemasLink} />
          ) : view?.kind === 'avro' ? (
            <AvroReadableView view={view} operationExtra={schemasLink} />
          ) : (
            <div className="banner banner-warn stack stack-tight" role="status">
              <p>{t('contratReadableUnreadable')}</p>
              {unreadable ? <p className="muted small">{t('contratReadableUnreadableDetail', { detail: unreadable })}</p> : null}
            </div>
          )}
        </>
      ) : null}
    </section>
  )
}

function DepositDialog({
  spaceId,
  branchId,
  contract,
  replacing,
  initialFile,
  url,
  onClose,
  onDone,
}: {
  spaceId: string
  branchId: string
  contract: ContratDetail
  replacing: string | null
  /** Fichier récupéré après « Ouvrir » (ticket 88b24cc4) : la version garde cette URL. */
  url?: string
  /** Déjà choisi par glisser-déposer sur la fiche : analysé à l'ouverture. */
  initialFile?: PickedFile
  onClose: () => void
  onDone: (name: string) => void
}) {
  const { t } = useTranslation()
  const invalidate = useInvalidate()
  const [file, setFile] = useState<PickedFile | null>(initialFile ?? null)
  const [analysis, setAnalysis] = useState<ContratVersionAnalysis | null>(null)
  const [name, setName] = useState(replacing ?? '')
  const [confirmReplace, setConfirmReplace] = useState(false)
  const analyze = useMutation({
    mutationFn: (picked: { name: string; content: string }) =>
      api.analyzeContratVersion(spaceId, branchId, contract.key, { filename: picked.name, content: picked.content }),
    onSuccess: (result) => {
      setAnalysis(result)
      if (!replacing) setName(result.suggested_name)
    },
  })
  // Le fichier déposé sur la fiche est analysé une fois, à l'ouverture (par la même
  // mutation que le fichier choisi dans la fenêtre).
  const started = useRef(false)
  const { mutate: analyzeFile } = analyze
  useEffect(() => {
    if (!initialFile || started.current) return
    started.current = true
    analyzeFile(initialFile)
  }, [initialFile, analyzeFile])
  const pick = (next: PickedFile) => {
    setFile(next)
    setAnalysis(null)
    setConfirmReplace(false)
    analyze.mutate(next)
  }
  const exists = contract.versions.find((v) => v.name === name.trim())
  const replaces = exists !== undefined
  const deposit = useMutation({
    mutationFn: () =>
      api.depositContratVersion(spaceId, branchId, contract.key, name.trim(), {
        filename: file!.name,
        content: file!.content,
        replace: replaces,
        ...(url ? { url } : {}),
      }),
    onSuccess: async () => {
      await invalidate()
      onDone(name.trim())
    },
  })
  const blockedByRaw = exists?.origin === 'raw'
  const canDeposit = !!file && !!analysis?.valid && !!name.trim() && !blockedByRaw && (!replaces || confirmReplace)
  return (
    <div className="modal-backdrop">
      <div role="dialog" aria-modal="true" aria-label={t('contratDepositTitle')} className="panel modal-panel stack">
        <div className="row modal-head">
          <h2>{replacing ? t('contratReplaceTitle', { name: replacing }) : t('contratDepositTitle')}</h2>
          <IconButton icon="close" label={t('close')} onClick={onClose} />
        </div>
        <p className="muted small">{t('contratDepositIntro', { format: t(`contratFormatLabel.${contract.format}`) })}</p>
        {url ? <p className="muted small">{t('contratUrlKept', { url })}</p> : null}
        <ContractDropZone onFile={pick} />
        <ContractPaste onFile={pick} />
        {file ? <p className="muted small mono">{file.name}</p> : null}
        <ErrorList messages={analyze.error ? errorMessages(t, analyze.error) : []} />
        {analysis ? (
          analysis.valid ? (
            <div className="stack stack-tight">
              <p>
                {t('contratDepositRecognized', { format: t(`contratFormatLabel.${analysis.format}`) })}
                {analysis.title ? ` — ${analysis.title}` : ''}
                {analysis.declared_version ? ` (${analysis.declared_version})` : ''}
              </p>
              {analysis.operations !== undefined ? (
                <p className="muted small">{t('contratDepositOperations', { count: analysis.operations })}</p>
              ) : null}
              {analysis.converted_from ? <p className="muted small">{t('contratSwaggerConverted')}</p> : null}
              {analysis.converted_to_yaml ? <p className="muted small">{t('contratJsonToYaml')}</p> : null}
              <label className="field">
                <span>{t('contratVersionName')}</span>
                <input
                  className="input mono"
                  aria-label={t('contratVersionName')}
                  value={name}
                  disabled={!!replacing}
                  onChange={(e) => {
                    setName(e.target.value.toLowerCase())
                    setConfirmReplace(false)
                  }}
                />
                <span className="muted small">
                  {!replacing && analysis.suggested_from && name === analysis.suggested_name
                    ? `${t(analysis.suggested_from === 'file' ? 'contratVersionFromFile' : 'contratVersionFromNext')} · `
                    : ''}
                  {t('contratVersionNameHelp')}
                </span>
              </label>
              {blockedByRaw ? <p className="text-danger">{t('contratVersionTakenByRaw', { name: name.trim() })}</p> : null}
              {replaces && !blockedByRaw ? (
                <label className="row">
                  <input type="checkbox" checked={confirmReplace} onChange={(e) => setConfirmReplace(e.target.checked)} />
                  <span>{t('contratReplaceConfirm', { name: name.trim() })}</span>
                </label>
              ) : null}
            </div>
          ) : (
            <p className="text-danger" role="alert">
              {analysis.error ? translateError(t, { error: analysis.error.code, error_args: { detail: analysis.error.detail } }) : null}
            </p>
          )
        ) : null}
        <ErrorList messages={deposit.error ? errorMessages(t, deposit.error) : []} />
        <div className="row modal-foot">
          <button type="button" className="btn" onClick={onClose}>
            {t('cancelEdit')}
          </button>
          <BusyButton
            type="button"
            className="btn btn-primary"
            busy={deposit.isPending}
            busyText={t('contratDepositing')}
            disabled={!canDeposit}
            onClick={() => deposit.mutate()}
          >
            {replaces ? t('contratReplace') : t('contratDeposit')}
          </BusyButton>
        </div>
      </div>
    </div>
  )
}

/** Les relations Flux qui citent le contrat (ticket 38b57b11), avec l'opération citée
 * — ou, pour un contrat de fichiers, le fichier, par son nom (ticket 9d0054a7) — et, si
 * elle ne tient plus, la raison (signalée, jamais bloquante). */
function FlowsSection({ contract }: { contract: ContratDetail }) {
  const { t } = useTranslation()
  const fileName = (key: string) => contract.files?.find((f) => f.key === key)?.name ?? key
  return (
    <section className="panel stack stack-tight" aria-label={t('contratFlows')}>
      <p className="panel-label">{t('contratFlows')}</p>
      {contract.flows.length === 0 ? <p className="muted">{t('contratNoFlow')}</p> : null}
      {contract.flows.length > 0 ? (
        <ul className="contrat-flows">
          {contract.flows.map((f, index) => (
            <li key={`${f.ref}-${f.operation}-${f.fichier ?? ''}-${index}`}>
              <Link to={cartoObjectPath(f.ref)}>{f.name}</Link>{' '}
              <span className="mono small muted">{f.operation || (f.fichier ? fileName(f.fichier) : t('flowContractWhole'))}</span>
              {f.broken ? (
                <span className="carto-model-warn small">
                  {' '}
                  {t(`cartoProblem_${f.broken}`, { detail: f.operation || f.fichier || contract.key })}
                </span>
              ) : null}
            </li>
          ))}
        </ul>
      ) : null}
    </section>
  )
}

function DocumentsSection({
  spaceId,
  branchId,
  contract,
  editable,
  shown,
  onShow,
  onAdd,
}: {
  spaceId: string
  branchId: string
  contract: ContratDetail
  editable: boolean
  shown: string | null
  onShow: (key: string | null) => void
  onAdd: () => void
}) {
  const { t } = useTranslation()
  const invalidate = useInvalidate()
  const remove = useMutation({
    mutationFn: (key: string) => api.removeContratDocument(spaceId, branchId, contract.key, key),
    onSuccess: async (_data, key) => {
      if (shown === key) onShow(null)
      await invalidate()
    },
  })
  const migrate = useMutation({
    mutationFn: (key: string) => api.migrateContratDocument(spaceId, branchId, contract.key, key),
    onSuccess: invalidate,
  })
  return (
    <section className="panel stack stack-tight" aria-label={t('contratDocuments')}>
      <div className="row">
        <p className="panel-label">{t('contratDocuments')}</p>
        {editable ? (
          <button type="button" className="btn btn-sm btn-primary" onClick={onAdd}>
            {t('contratAddDocument')}
          </button>
        ) : null}
      </div>
      <ErrorList messages={[remove.error, migrate.error].flatMap((e) => (e ? errorMessages(t, e) : []))} />
      {contract.document_list.length === 0 ? <p className="muted">{t('contratNoDocument')}</p> : null}
      {contract.document_list.length > 0 ? (
        <div className="table-wrap">
          <table className="table">
            <thead>
              <tr>
                <th>{t('contratDocumentKey')}</th>
                <th>{t('contratDocumentSubject')}</th>
                <th>{t('contratVersion')}</th>
                <th>{t('contratOrigin')}</th>
                <th>{t('contratVersionActions')}</th>
              </tr>
            </thead>
            <tbody>
              {contract.document_list.map((d) => (
                <DocumentRow
                  key={d.key}
                  document={d}
                  shown={shown === d.key}
                  editable={editable}
                  removing={remove.isPending && remove.variables === d.key}
                  onShow={() => onShow(shown === d.key ? null : d.key)}
                  onRemove={() => remove.mutate(d.key)}
                  migrating={migrate.isPending && migrate.variables === d.key}
                  onMigrate={() => migrate.mutate(d.key)}
                />
              ))}
            </tbody>
          </table>
        </div>
      ) : null}
    </section>
  )
}

function DocumentRow({
  document,
  shown,
  editable,
  removing,
  onShow,
  onRemove,
  migrating,
  onMigrate,
}: {
  document: ContratDocumentItem
  shown: boolean
  editable: boolean
  removing: boolean
  onShow: () => void
  onRemove: () => void
  migrating: boolean
  onMigrate: () => void
}) {
  const { t } = useTranslation()
  const [confirming, setConfirming] = useState(false)
  return (
    <tr {...clickableRow(document.available, shown, onShow)}>
      <td className="mono">{document.key}</td>
      <td>{document.subject}</td>
      <td className="mono">{document.version}</td>
      <td>
        {document.origin === 'written' ? (
          t('contratOriginWritten')
        ) : document.origin === 'file' ? (
          <span>
            {t('contratOriginFile')} <span className="mono small">{document.file}</span>
          </span>
        ) : (
          <span>
            {t('contratOriginRaw')} <span className="mono small">{document.source}</span> ·{' '}
            <span className="mono small">{document.path}</span>
          </span>
        )}
        {document.problems.map((p) => (
          <div key={p.code} className="carto-model-warn small">
            {problemText(t, p)}
          </div>
        ))}
      </td>
      <td>
        <span className="row">
          {editable && document.origin === 'raw' ? (
            <BusyButton type="button" className="btn btn-sm" busy={migrating} busyText={t('contratMigrating')} onClick={onMigrate}>
              {t('contratMigrate')}
            </BusyButton>
          ) : null}
          {editable ? (
            confirming ? (
              <>
                <BusyButton type="button" className="btn btn-sm btn-danger" busy={removing} busyText={t('contratDeleting')} onClick={onRemove}>
                  {t('contratRemoveConfirm')}
                </BusyButton>
                <button type="button" className="btn btn-sm" onClick={() => setConfirming(false)}>
                  {t('cancelEdit')}
                </button>
              </>
            ) : (
              <button type="button" className="btn btn-sm" onClick={() => setConfirming(true)}>
                {t('contratRemove')}
              </button>
            )
          ) : null}
        </span>
      </td>
    </tr>
  )
}

function AddDocumentDialog({
  spaceId,
  branchId,
  contract,
  onClose,
  onDone,
}: {
  spaceId: string
  branchId: string
  contract: ContratDetail
  onClose: () => void
  onDone: (key: string) => void
}) {
  const { t } = useTranslation()
  const invalidate = useInvalidate()
  const [key, setKey] = useState('')
  const [subject, setSubject] = useState('')
  const [version, setVersion] = useState('')
  // Rédigé dans Ossie, ou fichier joint tel quel (Gael, 24/12/2026 : tout type, 10 Mo).
  const [kind, setKind] = useState<'written' | 'file'>('written')
  const [file, setFile] = useState<File | null>(null)
  const tooLarge = file !== null && file.size > ATTACHMENT_MAX_BYTES
  const add = useMutation({
    mutationFn: () => {
      const body = { key: key.trim(), subject: subject.trim(), version }
      return kind === 'file' && file
        ? api.attachContratDocument(spaceId, branchId, contract.key, { ...body, file })
        : api.addContratDocument(spaceId, branchId, contract.key, body)
    },
    onSuccess: async () => {
      await invalidate()
      onDone(key.trim())
    },
  })
  return (
    <div className="modal-backdrop">
      <form
        role="dialog"
        aria-modal="true"
        aria-label={t('contratAddDocumentTitle')}
        className="panel modal-panel stack"
        onSubmit={(e) => {
          e.preventDefault()
          add.mutate()
        }}
      >
        <h2>{t('contratAddDocumentTitle')}</h2>
        <fieldset className="field contrat-document-kind">
          <legend>{t('contratDocumentKind')}</legend>
          <span className="row">
            <label className="row">
              <input
                type="radio"
                name="contrat-document-kind"
                checked={kind === 'written'}
                onChange={() => {
                  setKind('written')
                  // Le champ « Fichier » disparaît, et revient vide : le fichier choisi est
                  // oublié avec lui, rien ne part que l'écran ne montre plus (ticket E8).
                  setFile(null)
                }}
              />
              {t('contratDocumentKindWritten')}
            </label>
            <label className="row">
              <input type="radio" name="contrat-document-kind" checked={kind === 'file'} onChange={() => setKind('file')} />
              {t('contratDocumentKindFile')}
            </label>
          </span>
        </fieldset>
        {kind === 'file' ? (
          <label className="field">
            <span>{t('contratAttachmentFile')}</span>
            <input
              type="file"
              className="input"
              aria-label={t('contratAttachmentFile')}
              onChange={(e) => {
                const chosen = e.target.files?.[0] ?? null
                setFile(chosen)
                // Le sujet se propose depuis le nom du fichier, sans écraser ce qui est saisi.
                if (chosen && !subject.trim()) setSubject(chosen.name.replace(/\.[^.]*$/, ''))
              }}
            />
            <span className="muted small">{t('contratAttachmentHelp')}</span>
            {tooLarge ? <span className="field-error">{t('contratAttachmentTooLarge', { name: file.name })}</span> : null}
          </label>
        ) : null}
        <label className="field">
          <span>{t('contratDocumentKey')}</span>
          <input
            className="input mono"
            aria-label={t('contratDocumentKey')}
            value={key}
            onChange={(e) => setKey(e.target.value.toLowerCase())}
            autoFocus
          />
          <span className="muted small">{t('contratDocumentKeyHelp')}</span>
        </label>
        <label className="field">
          <span>{t('contratDocumentSubject')}</span>
          <input className="input" value={subject} onChange={(e) => setSubject(e.target.value)} />
        </label>
        <label className="field">
          <span>{t('contratDocumentVersion')}</span>
          <select className="input" value={version} onChange={(e) => setVersion(e.target.value)}>
            <option value="">{t('contratDocumentNoVersion')}</option>
            {contract.versions.map((v) => (
              <option key={v.name} value={v.name}>
                {v.view ? `${v.version ?? v.name} (${v.view_label || v.view})` : v.name}
              </option>
            ))}
          </select>
        </label>
        <ErrorList messages={add.error ? errorMessages(t, add.error) : []} />
        <div className="row modal-foot">
          <button type="button" className="btn" onClick={onClose}>
            {t('cancelEdit')}
          </button>
          <BusyButton
            type="submit"
            className="btn btn-primary"
            busy={add.isPending}
            busyText={t('contratSaving')}
            disabled={!key.trim() || !subject.trim() || (kind === 'file' && (!file || tooLarge))}
          >
            {t('contratAddDocument')}
          </BusyButton>
        </div>
      </form>
    </div>
  )
}
