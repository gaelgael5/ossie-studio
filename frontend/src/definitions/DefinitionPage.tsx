import { Suspense, useState } from 'react'
import type { Dispatch, SetStateAction } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { Link, useNavigate, useParams } from 'react-router'
import { api } from '../apiClient'
import type {
  DefinitionCulture,
  DefinitionDatasetLink,
  DefinitionDetail,
  DefinitionFieldLink,
  DefinitionFields,
  DefinitionObjectLink,
} from '../apiClient'
import { errorMessages } from '../errors'
import { BusyButton } from '../components/BusyButton'
import { ErrorList } from '../components/ErrorList'
import { IconButton } from '../components/IconButton'
import { LabelSlugFields, useLabelSlug } from '../components/LabelSlugFields'
import { MarkdownView } from '../components/MarkdownView'
import { NoBranchNote } from '../components/NoBranchNote'
import { NoSpaceNote } from '../components/NoSpaceNote'
import { lazyChunk } from '../lazyChunk'
import { UnsavedProvider, useSaveShortcut, useUnsaved } from '../referentiels/unsaved'
import { useWorkspace } from '../workspace'
import { useOpenedDocument } from '../search/recents'
import {
  CultureSelect,
  DefinitionCulturesEditor,
  DefinitionCulturesReading,
  cultureName,
  culturesComplete,
  culturesToSave,
  followsTerm,
  userCulture,
} from './DefinitionCultures'
import type { CultureDraft } from './DefinitionCultures'
import { DefinitionDataEditor, DefinitionDataReading } from './DefinitionData'
import { DefinitionDomainSelect } from './DefinitionDomainSelect'
import { DefinitionTermCultureEditor, DefinitionTermCultureReading } from './DefinitionTermCulture'
import { DefinitionObjectsEditor, DefinitionObjectsReading } from './DefinitionObjects'
import { DefinitionUsagesSection } from './DefinitionUsages'
import { DefinitionPropertiesReading } from './PropertyDefinition'
import { DefinitionAddedProperties, useDefinitionModel } from './DefinitionAddedProperties'
import { DEFINITIONS_QUERY, definitionProblemText } from './DefinitionsPage'
import { DEFINITIONS_PATH, definitionPath } from './paths'
import { ManagedCulturesProvider, managedOrNull, useDefaultCulture, useManagedCultures } from './managedCultures'
import { useSpaceCapabilities } from '../spaceCapabilities'

// Fiche d'une définition (epic « Définitions d'entreprise » b4ec4298, ticket 2b3be079) :
// en lecture d'abord, « Modifier » passe en édition, « Supprimer » demande confirmation.
// Le terme d'abord, la clé proposée depuis le terme et figée après la création (règle
// des écrans : `LabelSlugFields`). La définition se rédige et se lit avec l'éditeur des
// descriptions (BlockNote). Écritures dans le brouillon de la personne.
// « Ajouter une culture », en haut de la fiche (ticket 85b7abe2) : passe en édition avec un
// panneau de culture vide, qui prend le focus ; les cultures s'enregistrent avec le reste.
// Le terme et chaque synonyme ont leur culture, par défaut celle de la personne ; la
// définition a son exemple (ticket 85b7abe2, 15/12/2026).

const MarkdownEditor = lazyChunk(() => import('../components/MarkdownEditor'))
const EDITOR_ID = 'definition'
// Ce qui se relit après une écriture : la liste, la fiche et le brouillon.
const INVALIDATED = [DEFINITIONS_QUERY, 'definition', 'draft', 'draftChanges']

// Les panneaux de culture en édition se distinguent par un numéro, pas par leur code
// (pas encore choisi dans un panneau neuf).
let cultureIds = 0
function cultureDrafts(cultures: DefinitionCulture[] = []): CultureDraft[] {
  return cultures.map((c) => ({ ...c, id: ++cultureIds }))
}

/** Les cultures des synonymes, dans un ordre stable, pour savoir si elles ont changé. */
function culturesKey(cultures: Record<string, string>): string {
  return JSON.stringify(Object.entries(cultures).sort(([a], [b]) => a.localeCompare(b)))
}

export function DefinitionPage() {
  const ws = useWorkspace()
  const { key } = useParams()
  if (!ws.spaceId || !ws.branchId) {
    return (
      <main>
        {ws.spaceId ? <NoBranchNote spaceId={ws.spaceId} /> : <NoSpaceNote />}
      </main>
    )
  }
  return (
    <UnsavedProvider>
      <DefinitionScreen key={key ?? ''} spaceId={ws.spaceId} branchId={ws.branchId} definitionKey={key ?? null} />
    </UnsavedProvider>
  )
}

function DefinitionScreen({
  spaceId,
  branchId,
  definitionKey,
}: {
  spaceId: string
  branchId: string
  definitionKey: string | null
}) {
  const { t } = useTranslation()
  const detail = useQuery({
    queryKey: ['definition', spaceId, branchId, definitionKey],
    queryFn: () => api.getDefinition(spaceId, branchId, definitionKey!),
    enabled: definitionKey !== null,
  })
  useOpenedDocument(
    spaceId,
    definitionKey !== null && detail.data
      ? { documentType: 'definition', name: detail.data.term || definitionKey, url: definitionPath(definitionKey) }
      : null,
  )
  // Les cultures gérées (Réglages) : les menus de culture ne proposent qu'elles, et la
  // culture d'une nouvelle définition en dépend. Illisibles : aucune restriction.
  const managed = useManagedCultures(spaceId, branchId)
  if ((definitionKey !== null && !detail.data) || managed.isPending) {
    return (
      <main>
        <div className="breadcrumb">
          <Link to={DEFINITIONS_PATH}>{t('definitionsTitle')}</Link> › {definitionKey}
        </div>
        <ErrorList messages={detail.error ? errorMessages(t, detail.error) : []} />
        {detail.isPending || managed.isPending ? <p className="muted">{t('loading')}</p> : null}
      </main>
    )
  }
  return (
    <ManagedCulturesProvider value={managedOrNull(managed.data?.cultures)}>
      <DefinitionSheet spaceId={spaceId} branchId={branchId} detail={detail.data ?? null} />
    </ManagedCulturesProvider>
  )
}

function DefinitionSheet({
  spaceId,
  branchId,
  detail,
}: {
  spaceId: string
  branchId: string
  detail: DefinitionDetail | null
}) {
  const { t, i18n } = useTranslation()
  const navigate = useNavigate()
  const queryClient = useQueryClient()
  // La culture de la personne, ou une culture gérée si la sienne ne l'est pas.
  const mine = useDefaultCulture(userCulture(i18n.language))
  const editable = useSpaceCapabilities(spaceId).can('definitions:write')
  const isNew = detail === null
  const [editing, setEditing] = useState(isNew)
  const names = useLabelSlug(detail ? { label: detail.term, slug: detail.key } : undefined)
  const [text, setText] = useState(detail?.text ?? '')
  const [example, setExample] = useState(detail?.example ?? '')
  // Remonte l'éditeur (texte initial relu) quand on annule une modification.
  const [editorRound, setEditorRound] = useState(0)
  const [synonyms, setSynonyms] = useState<string[]>(detail?.synonyms ?? [])
  // Le domaine est un domaine de la cartographie (ticket 16148981) : son slug, ou la valeur
  // du fichier quand elle n'en désigne aucun (écrite avant, gardée telle quelle).
  const savedDomain = detail ? (detail.domain_slug ?? detail.domain) : ''
  const [domain, setDomain] = useState(savedDomain)
  const [owner, setOwner] = useState(detail?.owner ?? '')
  // Objets de la cartographie concernés (ticket 8b25f7c6).
  const [objects, setObjects] = useState<DefinitionObjectLink[]>(detail?.objects ?? [])
  // Datasets de domaine et champs d'assets (ticket 68678a0d).
  const [datasets, setDatasets] = useState<DefinitionDatasetLink[]>(detail?.datasets ?? [])
  const [dataFields, setDataFields] = useState<DefinitionFieldLink[]>(detail?.fields ?? [])
  // Culture du terme (ticket 85b7abe2) : celle de la personne pour une nouvelle définition ;
  // vide pour une définition d'avant sans culture (la langue détectée s'applique). Case des
  // pluriels (ticket 071aa423).
  const [culture, setCulture] = useState(detail ? (detail.culture_chosen ?? '') : mine)
  const detected = detail?.culture_detected ?? 'fr'
  // La culture des synonymes qui ne suivent pas celle du terme.
  const [synonymCultures, setSynonymCultures] = useState<Record<string, string>>(detail?.synonym_cultures ?? {})
  const [pluralsEnabled, setPluralsEnabled] = useState(detail?.plurals_enabled ?? true)
  // Le terme dans d'autres cultures (ticket 85b7abe2) ; `focusCulture` : le panneau ajouté.
  const [cultures, setCultures] = useState<CultureDraft[]>(() => cultureDrafts(detail?.cultures))
  const [focusCulture, setFocusCulture] = useState<number | null>(null)
  // Les valeurs des propriétés ajoutées par le modèle des définitions (ticket 9e8b6b9c).
  const savedAdded = detail?.added_properties ?? {}
  const [added, setAdded] = useState<Record<string, unknown>>(savedAdded)
  // Envoyées seulement quand le modèle a des propriétés : sans elles, la requête reste
  // celle d'avant le ticket, et le serveur garde ce que le fichier porte déjà.
  const modelDocument = useDefinitionModel(spaceId, branchId).data?.document
  const withModel = Object.keys((modelDocument?.properties as Record<string, unknown> | undefined) ?? {}).length > 0
  const [confirmDelete, setConfirmDelete] = useState(false)
  // Les domaines de la cartographie, proposés au choix.
  const list = useQuery({
    queryKey: [DEFINITIONS_QUERY, spaceId, branchId, '', ''],
    queryFn: () => api.listDefinitions(spaceId, branchId),
    enabled: editing,
  })

  const refs = objects.map((o) => o.ref)
  const datasetRefs = datasets.map(({ domain, dataset }) => ({ domain, dataset }))
  const fieldRefs = dataFields.map(({ source, asset, field }) => ({ source, asset, field }))
  const dataKey = (d: DefinitionDatasetLink[], f: DefinitionFieldLink[]) =>
    JSON.stringify([d.map((x) => [x.domain, x.dataset]), f.map((x) => [x.source, x.asset, x.field])])
  // Seuls les synonymes gardés dont la culture n'est pas (ou plus) celle du terme.
  const ownSynonymCultures = Object.fromEntries(
    synonyms.flatMap((s) => {
      const own = synonymCultures[s]
      return own && !followsTerm(own, culture, detected) ? [[s, own]] : []
    }),
  )
  const fields = (): DefinitionFields => ({
    term: names.label.trim(),
    text,
    synonyms,
    domain: domain.trim(),
    owner: owner.trim(),
    objects: refs,
    datasets: datasetRefs,
    fields: fieldRefs,
    culture: culture || null,
    synonym_cultures: ownSynonymCultures,
    example: example.trim(),
    plurals_enabled: pluralsEnabled,
    cultures: culturesToSave(cultures),
    ...(withModel ? { added_properties: added } : {}),
  })
  const dirty = isNew
    ? Boolean(
        names.label.trim() ||
          text.trim() ||
          example.trim() ||
          synonyms.length ||
          domain.trim() ||
          owner.trim() ||
          refs.length ||
          datasets.length ||
          dataFields.length ||
          cultures.length ||
          Object.keys(added).length,
      )
    : names.label !== detail.term ||
      text !== detail.text ||
      example.trim() !== (detail.example ?? '') ||
      synonyms.join('\n') !== detail.synonyms.join('\n') ||
      culturesKey(ownSynonymCultures) !== culturesKey(detail.synonym_cultures ?? {}) ||
      domain !== savedDomain ||
      owner !== detail.owner ||
      refs.join('\n') !== detail.objects.map((o) => o.ref).join('\n') ||
      dataKey(datasets, dataFields) !== dataKey(detail.datasets, detail.fields) ||
      culture !== (detail.culture_chosen ?? '') ||
      pluralsEnabled !== (detail.plurals_enabled ?? true) ||
      JSON.stringify(culturesToSave(cultures)) !== JSON.stringify(detail.cultures ?? []) ||
      JSON.stringify(added) !== JSON.stringify(savedAdded)
  const saveable =
    Boolean(names.label.trim()) && Boolean(text.trim()) && (!isNew || Boolean(names.finalSlug)) && culturesComplete(cultures)

  const invalidate = () => Promise.all(INVALIDATED.map((k) => queryClient.invalidateQueries({ queryKey: [k] })))
  const save = useMutation({
    mutationFn: () =>
      isNew
        ? api.createDefinition(spaceId, branchId, { key: names.finalSlug, ...fields() })
        : api.updateDefinition(spaceId, branchId, detail.key, fields()),
    onSuccess: async (saved) => {
      queryClient.setQueryData(['definition', spaceId, branchId, saved.key], saved)
      if (isNew) {
        release()
        navigate(definitionPath(saved.key), { replace: true })
        void invalidate()
        return
      }
      setEditing(false)
      await invalidate()
    },
  })
  const remove = useMutation({
    mutationFn: () => api.deleteDefinition(spaceId, branchId, detail?.key ?? ''),
    onSuccess: async () => {
      release()
      navigate(DEFINITIONS_PATH)
      void invalidate()
    },
    onError: () => setConfirmDelete(false),
  })
  const release = useUnsaved(
    EDITOR_ID,
    { label: detail?.term ?? t('definitionNewTitle'), dirty: editing && dirty, saveable },
    () => save.mutateAsync(),
  )
  useSaveShortcut(() => EDITOR_ID)

  // Le formulaire repart de la dernière lecture de la fiche : à l'annulation, et à l'entrée
  // en modification (bug C7) — l'écran relit la définition en arrière-plan pendant qu'elle
  // est en lecture, et les états ci-dessus gardaient les valeurs de l'ouverture : « Enregistrer »
  // écrasait alors sans message ce qui avait été écrit entre-temps.
  const load = (from: DefinitionDetail) => {
    names.load(from.term, from.key)
    setText(from.text)
    setExample(from.example ?? '')
    setSynonyms(from.synonyms)
    setSynonymCultures(from.synonym_cultures ?? {})
    setDomain(from.domain_slug ?? from.domain)
    setOwner(from.owner)
    setObjects(from.objects)
    setDatasets(from.datasets)
    setDataFields(from.fields)
    setCulture(from.culture_chosen ?? '')
    setPluralsEnabled(from.plurals_enabled ?? true)
    setCultures(cultureDrafts(from.cultures))
    setAdded(from.added_properties ?? {})
    setFocusCulture(null)
    setEditorRound((n) => n + 1)
  }
  const edit = () => {
    if (detail) load(detail)
    setEditing(true)
  }

  const cancel = () => {
    if (isNew) {
      release()
      navigate(DEFINITIONS_PATH)
      return
    }
    load(detail)
    save.reset()
    setEditing(false)
  }

  // Bouton du haut : un panneau de culture vide, en édition, qui prend le focus. Hors
  // modification, le formulaire repart d'abord de la dernière lecture (bug C7).
  const addCulture = () => {
    if (!editing) edit()
    const [added] = cultureDrafts([{ culture: '', term: '', text: '', example: '' }])
    setCultures((all) => [...all, added])
    setFocusCulture(added.id)
  }
  const addCultureButton = (
    <button type="button" className="btn" onClick={addCulture}>
      {t('definitionCultureAdd')}
    </button>
  )

  const title = isNew ? names.label.trim() || t('definitionNewTitle') : editing ? names.label : detail.term
  return (
    <main>
      <div className="breadcrumb">
        <Link to={DEFINITIONS_PATH}>{t('definitionsTitle')}</Link> › {isNew ? t('definitionNewTitle') : detail.term}
      </div>
      <div className="row page-head">
        <div>
          <h1 className="page-title">{title}</h1>
          <div className="carto-type-head">
            {!isNew ? <span className="pill carto-key">{detail.key}</span> : null}
            {!isNew && detail.domain ? <span className="carto-layer-chip">{detail.domain_label}</span> : null}
            {detail?.state === 'created' ? <span className="badge carto-badge-new">{t('cartoNew')}</span> : null}
            {detail?.state === 'modified' ? <span className="badge badge-warn">{t('cartoUnpublished')}</span> : null}
          </div>
        </div>
        {editable ? (
          <div className="page-actions">
            {!editing ? (
              <>
                <button type="button" className="btn" onClick={edit}>
                  {t('definitionEdit')}
                </button>
                {addCultureButton}
                {confirmDelete ? (
                  <>
                    <span className="muted small">{t('definitionDeleteConfirm')}</span>
                    <BusyButton
                      type="button"
                      className="btn btn-danger"
                      busy={remove.isPending}
                      busyText={t('definitionDeleting')}
                      onClick={() => remove.mutate()}
                    >
                      {t('definitionDeleteYes')}
                    </BusyButton>
                    <button type="button" className="btn" onClick={() => setConfirmDelete(false)}>
                      {t('cancelEdit')}
                    </button>
                  </>
                ) : (
                  <button type="button" className="btn" onClick={() => setConfirmDelete(true)}>
                    {t('definitionDelete')}
                  </button>
                )}
              </>
            ) : (
              <>
                {addCultureButton}
                <button type="button" className="btn" onClick={cancel}>
                  {t('refCancel')}
                </button>
                <BusyButton
                  type="button"
                  className="btn btn-primary"
                  busy={save.isPending}
                  busyText={t('refSaveBusy')}
                  disabled={!dirty || !saveable}
                  onClick={() => save.mutate()}
                >
                  {isNew ? t('definitionCreate') : t('refSave')}
                </BusyButton>
              </>
            )}
          </div>
        ) : null}
      </div>
      <ErrorList messages={[...(save.error ? errorMessages(t, save.error) : []), ...(remove.error ? errorMessages(t, remove.error) : [])]} />
      {detail && detail.problems.length > 0 ? (
        <ul className="carto-model-warn">
          {detail.problems.map((p, i) => (
            <li key={`${p.code}-${i}`}>{definitionProblemText(t, p)}</li>
          ))}
        </ul>
      ) : null}
      {editing ? (
        <>
          <section className="panel carto-section stack" aria-label={t('definitionIdentity')}>
            <LabelSlugFields
              idPrefix="definition"
              state={names}
              labelText={t('definitionTerm')}
              slugText={t('definitionKey')}
              slugLocked={!isNew}
              // La clé d'une définition existante est déjà sous le titre : pas répétée.
              slugHidden={!isNew}
            />
            <div className="field">
              <span className="field-label">
                {t('definitionText')} <span className="text-danger">*</span>
              </span>
              <div className="carto-doc">
                <Suspense fallback={<p className="muted">{t('loading')}</p>}>
                  <MarkdownEditor
                    key={editorRound}
                    initial={text}
                    label={t('definitionText')}
                    onReady={() => undefined}
                    onChange={setText}
                  />
                </Suspense>
              </div>
            </div>
            <div className="field">
              <label className="field-label" htmlFor="definition-example">
                {t('definitionExample')}
              </label>
              <textarea
                id="definition-example"
                className="textarea"
                rows={2}
                value={example}
                placeholder={t('definitionExamplePlaceholder')}
                onChange={(e) => setExample(e.target.value)}
              />
            </div>
            <SynonymsEditor
              value={synonyms}
              onChange={setSynonyms}
              cultures={ownSynonymCultures}
              onCultures={setSynonymCultures}
              follows={(code) => followsTerm(code, culture, detected)}
              initialCulture={mine}
            />
            <DefinitionTermCultureEditor
              spaceId={spaceId}
              branchId={branchId}
              definitionKey={detail?.key ?? ''}
              term={names.label}
              synonyms={synonyms}
              synonymCultures={ownSynonymCultures}
              culture={culture}
              onCulture={setCulture}
              suggestible={!isNew && !detail.culture_chosen}
              pluralsEnabled={pluralsEnabled}
              onPluralsEnabled={setPluralsEnabled}
              detected={detected}
            />
            {/* Les propriétés du modèle, juste avant le domaine (Gael, 15/12/2026). */}
            <DefinitionAddedProperties
              spaceId={spaceId}
              branchId={branchId}
              values={added}
              saved={savedAdded}
              onChange={setAdded}
              embedded
            />
            <div className="form-grid">
              <div className="field">
                <label className="field-label" htmlFor="definition-domain">
                  {t('definitionDomain')}
                </label>
                <DefinitionDomainSelect
                  value={domain}
                  onChange={setDomain}
                  options={
                    list.data?.domains ??
                    (detail?.domain_slug ? [{ slug: detail.domain_slug, label: detail.domain_label }] : [])
                  }
                  unknown={detail && !detail.domain_slug ? detail.domain : ''}
                />
                <span className="field-hint">{t('definitionDomainHint')}</span>
              </div>
              <div className="field">
                <label className="field-label" htmlFor="definition-owner">
                  {t('definitionOwner')}
                </label>
                <input id="definition-owner" className="input" value={owner} onChange={(e) => setOwner(e.target.value)} />
                <span className="field-hint">{t('definitionOwnerHint')}</span>
              </div>
            </div>
            <DefinitionObjectsEditor spaceId={spaceId} branchId={branchId} value={objects} onChange={setObjects} />
            <DefinitionDataEditor
              spaceId={spaceId}
              branchId={branchId}
              datasets={datasets}
              fields={dataFields}
              onDatasets={setDatasets}
              onFields={setDataFields}
            />
          </section>
          <DefinitionCulturesEditor value={cultures} onChange={setCultures} focusId={focusCulture} termCulture={culture} />
        </>
      ) : (
        <DefinitionReading spaceId={spaceId} branchId={branchId} detail={detail!} />
      )}
    </main>
  )
}

function DefinitionReading({ spaceId, branchId, detail }: { spaceId: string; branchId: string; detail: DefinitionDetail }) {
  const { t } = useTranslation()
  return (
    <>
      <section className="panel carto-section" aria-label={t('definitionText')}>
        <h2 className="carto-detail-title">{t('definitionText')}</h2>
        <div className="carto-doc">
          <MarkdownView markdown={detail.text} label={t('definitionText')} />
        </div>
        {detail.example ? (
          <dl className="ref-import-run-facts">
            <dt>{t('definitionExample')}</dt>
            <dd className="definition-culture-example">{detail.example}</dd>
          </dl>
        ) : null}
      </section>
      <DefinitionCulturesReading cultures={detail.cultures ?? []} />
      {/* Les propriétés du modèle avant les synonymes et le domaine, comme en édition. */}
      <DefinitionAddedProperties
        spaceId={spaceId}
        branchId={branchId}
        values={detail.added_properties ?? {}}
        saved={detail.added_properties ?? {}}
      />
      <section className="panel carto-section" aria-label={t('definitionDetails')}>
        <h2 className="carto-detail-title">{t('definitionDetails')}</h2>
        <dl className="ref-import-run-facts">
          <dt>{t('definitionSynonyms')}</dt>
          <dd>
            {detail.synonyms.length > 0 ? (
              <span className="pg-chips">
                {detail.synonyms.map((s) => (
                  <span key={s} className="pg-tag">
                    {s}
                    <SynonymCulture code={detail.synonym_cultures?.[s]} />
                  </span>
                ))}
              </span>
            ) : (
              <span className="muted">—</span>
            )}
          </dd>
          <DefinitionTermCultureReading detail={detail} />
          <dt>{t('definitionDomain')}</dt>
          <dd>
            {detail.domain ? (
              <>
                {detail.domain_label}
                {!detail.domain_slug ? <span className="muted small"> ({t('definitionDomainAbsent')})</span> : null}
              </>
            ) : (
              <span className="muted">—</span>
            )}
          </dd>
          <dt>{t('definitionOwner')}</dt>
          <dd>{detail.owner || <span className="muted">—</span>}</dd>
        </dl>
      </section>
      <DefinitionObjectsReading objects={detail.objects} />
      {/* Où le terme est employé, repéré à l'enregistrement des textes (ticket c56a976a). */}
      <DefinitionUsagesSection spaceId={spaceId} branchId={branchId} definitionKey={detail.key} />
      <DefinitionDataReading datasets={detail.datasets} fields={detail.fields} />
      <DefinitionPropertiesReading properties={detail.properties ?? []} />
    </>
  )
}

/** La pastille de la culture d'un synonyme qui n'est pas dans celle du terme. */
function SynonymCulture({ code }: { code?: string }) {
  const { i18n } = useTranslation()
  if (!code) return null
  return (
    <span className="pill carto-key" title={cultureName(code, i18n.language)}>
      {code}
    </span>
  )
}

interface SynonymsProps {
  value: string[]
  onChange: (next: string[]) => void
  /** La culture des synonymes qui ne sont pas dans celle du terme. */
  cultures: Record<string, string>
  onCultures: Dispatch<SetStateAction<Record<string, string>>>
  /** Vrai : un synonyme de cette culture est dans la culture du terme (rien à retenir). */
  follows: (code: string) => boolean
  /** La culture proposée pour un nouveau synonyme : celle de la personne. */
  initialCulture: string
}

/** Les synonymes et abréviations : une liste de textes, ajoutés un à un, chacun dans la
 *  culture choisie à côté de la saisie (ticket 85b7abe2). */
function SynonymsEditor({ value, onChange, cultures, onCultures, follows, initialCulture }: SynonymsProps) {
  const { t } = useTranslation()
  const [draft, setDraft] = useState('')
  const [draftCulture, setDraftCulture] = useState(initialCulture)
  const add = () => {
    const text = draft.trim()
    if (!text) return
    if (!value.some((v) => v.toLowerCase() === text.toLowerCase())) {
      onChange([...value, text])
      // Dans la culture du terme, le synonyme la suit, même si elle change ensuite.
      onCultures((all) => {
        const others = Object.fromEntries(Object.entries(all).filter(([s]) => s !== text))
        return follows(draftCulture) ? others : { ...others, [text]: draftCulture }
      })
    }
    setDraft('')
  }
  return (
    <div className="field">
      <label className="field-label" htmlFor="definition-synonym">
        {t('definitionSynonyms')}
      </label>
      {value.length > 0 ? (
        <span className="pg-chips pg-chips-edit">
          {value.map((s, i) => (
            <span key={s} className="pg-tag pg-chip">
              {s}
              <SynonymCulture code={cultures[s]} />
              <IconButton
                icon="remove"
                plain
                label={t('definitionSynonymRemove', { value: s })}
                onClick={() => onChange(value.filter((_, j) => j !== i))}
              />
            </span>
          ))}
        </span>
      ) : null}
      <div className="row">
        <input
          id="definition-synonym"
          className="input"
          value={draft}
          placeholder={t('definitionSynonymPlaceholder')}
          onChange={(e) => setDraft(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === 'Enter') {
              e.preventDefault()
              add()
            }
          }}
        />
        <CultureSelect
          id="definition-synonym-culture"
          label={t('definitionSynonymCulture')}
          value={draftCulture}
          onChange={setDraftCulture}
        />
        <button type="button" className="btn btn-sm" disabled={!draft.trim()} onClick={add}>
          {t('definitionSynonymAdd')}
        </button>
      </div>
      <span className="field-hint">{t('definitionSynonymsHint')}</span>
    </div>
  )
}
