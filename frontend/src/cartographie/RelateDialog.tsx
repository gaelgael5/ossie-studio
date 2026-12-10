import { useEffect, useMemo, useRef, useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { useNavigate } from 'react-router-dom'
import { api } from '../apiClient'
import type { CartoCatalog, CartoObjectSummary, CartoRelationTypeChoice } from '../apiClient'
import { ApiRequestError, errorMessages } from '../errors'
import { BusyButton } from '../components/BusyButton'
import { ErrorList } from '../components/ErrorList'
import type { FieldProblems } from '../referentiels/ValuePanel'
import { asciiLower, slugify } from '../slug'
import { ArchimateIcon } from './ArchimateIcon'
import { FoldedProperties, missingRequired } from './FoldedProperties'
import { TrigramField, trigramBlocks } from './TrigramField'
import type { Props } from './FoldedProperties'
import { NEW_OBJECT_PATH, cartoObjectPath } from './ObjectsTab'
import { IconButton } from '../components/IconButton'
import { CREATE, cartoKind, gestureState, useKindRights } from '../kindRights'

// Fenêtre « Nouvelle relation » (ticket b58a0a13, maquette « popup Nouvelle
// relation ») : depuis un objet ou une relation (la source), choisir la cible (un
// objet ou une relation), puis le type parmi les seuls types que les règles
// d'ArchiMate permettent entre les deux, puis la clé, le nom, les attributs du
// type (sens d'un accès…) et les propriétés ajoutées. La relation est écrite dans
// son propre fichier ; sa documentation se rédige ensuite dans sa fiche.
// Depuis l'éditeur BPMN (« Créer la relation », ticket 48335b93) : la cible et le type
// arrivent pré-remplis, et la fenêtre se ferme sans quitter l'éditeur (`onCreated`).
// Gael, 01/12 : la liste des cibles ne propose que les objets des types reliables depuis
// la source (règle effective : ArchiMate, moins les relations désactivées du type, plus
// celles ajoutées) ; depuis la fiche d'un objet, une cible absente se crée à la volée :
// « créez-la » mène à la création d'un objet, limitée à ces types, puis revient ici.

const KEY_FORMAT = /^[A-Z0-9]+(?:-[A-Z0-9]+)*$/
const RESULTS = 8

export interface RelateSource {
  key: string
  /** `type/CLÉ` (ticket 421832ee) : ce que la relation écrit comme source. */
  ref: string
  name: string
  type_title: string
  archimate: string
}

/** La création d'un objet à relier ensuite à `source` (`type/CLÉ`) : ses types sont ceux
 * que la source peut relier, et l'objet créé revient à la source pour la relation. */
export function relateNewObjectPath(source: string): string {
  return `${NEW_OBJECT_PATH}?relier=${encodeURIComponent(source)}`
}

/** La clé proposée depuis le nom (règle commune des créations, bug 59039146 : « le
 * label génère le slug ») : son slug en majuscules, libre dans le type de la relation
 * (suffixe -2, -3… si elle est prise). Vide si le nom n'a ni lettre ni chiffre : la
 * personne la saisit alors elle-même. Avant, elle venait des clés des deux extrémités,
 * sans lien avec le nom. La même fonction sert à la création d'un objet
 * (`CartoObjectPage`, ticket 62a8c315), qui avait la sienne avec une autre règle
 * (bug e5f34151 : « Cœur de métier » donnait `C-UR-DE-METIER`). */
export function keyFromName(name: string, taken: Set<string>): string {
  const base = slugify(name).toUpperCase()
  if (!base || !taken.has(base)) return base
  let n = 2
  while (taken.has(`${base}-${n}`)) n += 1
  return `${base}-${n}`
}

function capitalize(text: string): string {
  return text ? text[0].toUpperCase() + text.slice(1) : text
}

export function RelateDialog({
  spaceId,
  branchId,
  catalog,
  source,
  objects,
  onClose,
  initialTarget = null,
  initialArchimate = '',
  onCreated,
  stayOnSource = false,
}: {
  spaceId: string
  branchId: string
  catalog: CartoCatalog
  source: RelateSource
  objects: CartoObjectSummary[]
  onClose: () => void
  /** La cible déjà choisie. */
  initialTarget?: CartoObjectSummary | null
  /** Le type ArchiMate à choisir d'office, s'il est permis et que l'espace en a un. */
  initialArchimate?: string
  /** Après la création, à la place d'ouvrir la fiche de la relation (`type/CLÉ`). */
  onCreated?: (ref: string) => void
  /** Après la création, rester sur l'écran de la source (sa fiche) au lieu d'ouvrir la relation. */
  stayOnSource?: boolean
}) {
  const { t } = useTranslation()
  const queryClient = useQueryClient()
  const navigate = useNavigate()
  const [search, setSearch] = useState('')
  const [target, setTarget] = useState<CartoObjectSummary | null>(initialTarget)
  const [choice, setChoice] = useState<CartoRelationTypeChoice | null>(null)
  // Une clé est unique dans son type : la clé proposée évite celles des relations
  // (de tous types : le type n'est pas encore choisi).
  const [typedKey, setKey] = useState('')
  const [keyTouched, setKeyTouched] = useState(false)
  const [name, setName] = useState('')
  const [nameTouched, setNameTouched] = useState(false)
  // Trigramme de la relation (ticket 77a0c330 : « ce sont des objets à part entière »),
  // facultatif dans ce lot.
  const [trigram, setTrigram] = useState('')
  const [properties, setProperties] = useState<Props>({})
  const [opened, setOpened] = useState<string[]>([])
  const byName = useMemo(() => new Map(catalog.types.map((ty) => [ty.name, ty])), [catalog])
  const taken = useMemo(
    () => new Set(objects.filter((o) => (choice ? o.type === choice.slug : o.is_relation)).map((o) => o.key)),
    [objects, choice],
  )
  // Seuls les objets des types reliables depuis la source sont proposés comme cibles.
  const targets = useQuery({
    queryKey: ['carto-relation-targets', spaceId, branchId, source.ref],
    queryFn: () => api.listRelationTargets(spaceId, branchId, source.ref),
  })
  const reachable = useMemo(() => new Set(targets.data?.types ?? []), [targets.data])
  const needle = asciiLower(search.trim())
  const results = objects
    .filter(
      (o) =>
        o.ref !== source.ref &&
        reachable.has(o.type) &&
        (!needle || asciiLower(`${o.name} ${o.key} ${o.trigram ?? ''}`).includes(needle)),
    )
    .slice(0, RESULTS)
  // Créer la cible à la volée : depuis la fiche d'un objet seulement (un éditeur qui
  // ouvre cette fenêtre garde la main, `onCreated`).
  const canCreate = !onCreated
  const createTarget = () => {
    onClose()
    navigate(relateNewObjectPath(source.ref), { state: { from: { ref: source.ref, name: source.name } } })
  }
  const allowed = useQuery({
    queryKey: ['carto-relation-types', spaceId, branchId, source.ref, target?.ref],
    queryFn: () => api.listRelationTypes(spaceId, branchId, source.ref, target!.ref),
    enabled: target !== null,
  })
  const withoutType = (allowed.data?.archimate ?? []).filter((a) => !(allowed.data?.types ?? []).some((ty) => ty.archimate === a))

  // Nom et clé proposés tant que la personne ne les a pas saisis.
  const propose = (nextTarget: CartoObjectSummary | null, nextChoice: CartoRelationTypeChoice | null) => {
    if (nextTarget && nextChoice && !nameTouched) {
      const verb = byName.get(nextChoice.archimate)?.verbs?.out ?? nextChoice.title
      setName(capitalize(`${verb} ${nextTarget.name}`))
    }
  }
  const chooseTarget = (next: CartoObjectSummary) => {
    setTarget(next)
    setChoice(null)
    setProperties({})
    setOpened([])
    propose(next, null)
  }
  const chooseType = (next: CartoRelationTypeChoice) => {
    setChoice(next)
    setProperties({})
    setOpened([])
    propose(target, next)
  }

  // Droit « créer » par type de relation (ticket e33f145d) : un type interdit reste affiché,
  // grisé avec la raison au survol, et n'est jamais choisi d'office.
  const can = useKindRights(spaceId)
  const gesture = (ty: CartoRelationTypeChoice) => gestureState(t, { allowed: can(cartoKind(ty.slug, true), CREATE) })
  // Le type demandé, choisi d'office une fois les types permis connus.
  const latestChoose = useRef(chooseType)
  latestChoose.current = chooseType
  const latestGesture = useRef(gesture)
  latestGesture.current = gesture
  const preset = useRef(false)
  useEffect(() => {
    if (preset.current || !initialArchimate) return
    const found = allowed.data?.types.find((ty) => ty.archimate === initialArchimate)
    if (found && !latestGesture.current(found).disabled) {
      preset.current = true
      latestChoose.current(found)
    }
  }, [allowed.data, initialArchimate])
  // Un seul type de relation permis vers la cible : coché d'office (Gael, 01/12 : « quand
  // une seule relation est possible, il faut la cocher par défaut ») ; le nom et la clé
  // proposés suivent. Rejoué à chaque cible (les types permis changent avec elle).
  useEffect(() => {
    const types = allowed.data?.types ?? []
    if (target && !choice && types.length === 1 && !latestGesture.current(types[0]).disabled) latestChoose.current(types[0])
  }, [allowed.data, target, choice])

  // La clé suit le nom tant qu'elle n'a pas été saisie (le nom proposé l'entraîne aussi).
  const key = keyTouched ? typedKey : keyFromName(name, taken)
  const keyError = !key ? null : !KEY_FORMAT.test(key) ? t('cartoKeyFormat') : taken.has(key) ? t('cartoKeyTaken') : null
  const schema = choice?.object_schema ?? null
  const missing = missingRequired(schema, properties)
  const ready = Boolean(
    target &&
      choice &&
      !gesture(choice).disabled &&
      key &&
      !keyError &&
      name.trim() &&
      missing.length === 0 &&
      !trigramBlocks(trigram, objects, null),
  )
  // Source ou cible verrouillée (ticket fb3e6ee5) : la création est grisée, raison au survol ;
  // le serveur la refuserait de toute façon (403 `object_locked`).
  const lockedEnds = allowed.data?.verrouillees ?? []
  const lockedHint = lockedEnds.length > 0 ? t('cartoConnectLockedEnds', { ends: lockedEnds.join(', ') }) : undefined
  // Les deux raisons de griser « Créer », combinées (ticket e33f145d) : verrou, puis droit.
  const createGesture = gestureState(t, { allowed: !choice || !gesture(choice).disabled, locked: lockedHint })
  const create = useMutation({
    mutationFn: () =>
      api.createCartoObject(spaceId, branchId, {
        key,
        type: choice!.slug,
        name: name.trim(),
        documentation: '',
        properties,
        source: source.ref,
        target: target!.ref,
        // Absent = aucun trigramme (création) : seulement s'il est saisi.
        ...(trigram.trim() ? { trigram } : {}),
      }),
    onSuccess: (saved) => {
      // La fenêtre se ferme tout de suite (Gael, 07/12/2026 : « c'est très long ») : les
      // listes, les fiches et le brouillon se relisent en arrière-plan. Attendre leur
      // relecture, liste complète des objets comprise, retenait la fenêtre plusieurs secondes.
      queryClient.setQueryData(['carto-object', spaceId, branchId, saved.ref], saved)
      void Promise.all(
        ['carto-objects', 'carto-object', 'carto-types', 'draft', 'draftChanges'].map((k) =>
          queryClient.invalidateQueries({ queryKey: [k] }),
        ),
      )
      onClose()
      if (onCreated) onCreated(saved.ref)
      else if (!stayOnSource) navigate(cartoObjectPath(saved.ref), { state: { from: { ref: source.ref, name: source.name } } })
    },
  })
  // Une obligatoire vide est signalée par la fiche (validation du schéma) ; seuls les
  // refus du serveur s'ajoutent sous les champs.
  const problems: FieldProblems = new Map()
  const serverProblems =
    create.error instanceof ApiRequestError && Array.isArray(create.error.body.error_args?.problems)
      ? (create.error.body.error_args.problems as { code: string; field: string; detail?: string }[])
      : []
  const arrowLabel = choice
    ? [choice.title, attributeLabel(choice, properties, byName)].filter(Boolean).join(' · ')
    : t('cartoRelateChooseType')
  return (
    <div className="dialog-backdrop">
      <form
        role="dialog"
        aria-label={t('cartoRelateTitle')}
        className="panel dialog-panel dialog-wide stack"
        onSubmit={(e) => {
          e.preventDefault()
          if (ready && !createGesture.disabled) create.mutate()
        }}
      >
        <div className="row dialog-head">
          <h2>{t('cartoRelateTitle')}</h2>
          <IconButton icon="close" label={t('close')} onClick={onClose} />
        </div>
        <ErrorList messages={create.error ? errorMessages(t, create.error) : []} />
        {serverProblems.length > 0 ? (
          <ul className="carto-problems">
            {serverProblems.map((p, i) => (
              <li key={i} className="mono small">
                {p.field ? `${p.field} · ` : ''}
                {/* `detail` : le trigramme pris nomme son porteur (ticket 77a0c330). */}
                {t(`cartoProblem_${p.code}`, { detail: p.detail ?? '', defaultValue: p.code })}
              </li>
            ))}
          </ul>
        ) : null}
        <div className="carto-band carto-relate-band">
          <EndCard label={t('cartoEnd_source')} name={source.name} keyValue={source.key} typeTitle={source.type_title} icon={byName.get(source.archimate)?.icon} />
          <div className="carto-arrow">
            <span>{arrowLabel}</span>
            <span className="carto-arrow-line" aria-hidden="true" />
          </div>
          {target ? (
            <EndCard
              label={t('cartoEnd_target')}
              name={target.name}
              keyValue={target.key}
              typeTitle={target.is_relation ? t('cartoRelationOf', { type: target.type_title }) : target.type_title}
              icon={byName.get(target.archimate)?.icon}
            />
          ) : canCreate ? (
            <div className="carto-end carto-end-empty muted">
              <span>
                {t('cartoRelateChooseTargetOr')}{' '}
                <button type="button" className="btn-link" onClick={createTarget}>
                  {t('cartoRelateCreateTarget')}
                </button>
              </span>
            </div>
          ) : (
            <div className="carto-end carto-end-empty muted">{t('cartoRelateChooseTarget')}</div>
          )}
        </div>
        <div className="carto-add">
          <div className="stack">
            <div className="row carto-relate-target-head">
              <h3 className="carto-detail-title">{t('cartoRelateStepTarget')}</h3>
              {canCreate ? (
                <button type="button" className="btn btn-sm" onClick={createTarget}>
                  {t('cartoRelateCreateObject')}
                </button>
              ) : null}
            </div>
            <input
              type="search"
              className="input"
              aria-label={t('cartoObjectSearch')}
              placeholder={t('cartoObjectSearch')}
              value={search}
              onChange={(e) => setSearch(e.target.value)}
            />
            <div className="carto-type-list" role="listbox" aria-label={t('cartoRelateStepTarget')}>
              <ErrorList messages={targets.error ? errorMessages(t, targets.error) : []} />
              {targets.isLoading ? <p className="muted">{t('loading')}</p> : null}
              {targets.data && reachable.size === 0 ? (
                <p className="muted">{t('cartoRelateNoTargetType', { name: source.name })}</p>
              ) : null}
              {targets.data && reachable.size > 0 && results.length === 0 ? <p className="muted">{t('cartoObjectsNone')}</p> : null}
              {results.map((o) => (
                <button
                  key={o.ref}
                  type="button"
                  role="option"
                  aria-selected={target?.ref === o.ref}
                  className={`carto-type-item carto-target-item${target?.ref === o.ref ? ' active' : ''}`}
                  onClick={() => chooseTarget(o)}
                >
                  {byName.get(o.archimate) ? <ArchimateIcon svg={byName.get(o.archimate)!.icon} /> : null}
                  <span>{o.name}</span>
                  <span className="mono muted small">{o.key}</span>
                  <span className="mono muted small carto-target-type">
                    {o.is_relation ? t('cartoRelationOf', { type: o.type_title }) : o.type_title}
                  </span>
                </button>
              ))}
            </div>
            <h3 className="carto-detail-title">{t('cartoRelateStepType')}</h3>
            {!target ? <p className="muted">{t('cartoRelateChooseTarget')}</p> : null}
            {target && allowed.isLoading ? <p className="muted">{t('loading')}</p> : null}
            <ErrorList messages={allowed.error ? errorMessages(t, allowed.error) : []} />
            {target && allowed.data && allowed.data.archimate.length === 0 ? (
              <p className="empty-note">{t('cartoRelateNone')}</p>
            ) : null}
            <div className="stack" role="radiogroup" aria-label={t('cartoRelateStepType')}>
              {(allowed.data?.types ?? []).map((ty) => {
                const info = byName.get(ty.archimate)
                const state = gesture(ty)
                return (
                  <label
                    key={ty.slug}
                    className={`carto-choice${choice?.slug === ty.slug ? ' active' : ''}${state.disabled ? ' disabled' : ''}`}
                    title={state.reason ?? undefined}
                  >
                    <input
                      type="radio"
                      name="carto-relation-type"
                      checked={choice?.slug === ty.slug}
                      disabled={state.disabled}
                      onChange={() => chooseType(ty)}
                    />
                    <span>
                      <strong>{ty.title}</strong>
                      <span className="muted small carto-choice-def">
                        {byName.get(source.archimate)?.label ?? source.archimate} → {byName.get(target?.archimate ?? '')?.label ?? target?.archimate} :{' '}
                        {ty.definition || info?.definition}
                      </span>
                    </span>
                  </label>
                )
              })}
            </div>
            {withoutType.length > 0 ? (
              <p className="muted small">
                {t('cartoRelateWithoutType', { types: withoutType.map((a) => byName.get(a)?.label ?? a).join(', ') })}
              </p>
            ) : null}
          </div>
          <div className="stack">
            <h3 className="carto-detail-title">{t('cartoRelateStepRelation')}</h3>
            <div className="field">
              <label className="field-label" htmlFor="carto-relate-name">
                {t('cartoName')} <span className="text-danger">*</span>
              </label>
              <input
                id="carto-relate-name"
                className="input"
                value={name}
                onChange={(e) => {
                  setName(e.target.value)
                  setNameTouched(true)
                }}
              />
            </div>
            <div className="field">
              <label className="field-label" htmlFor="carto-relate-key">
                {t('cartoKey')} <span className="text-danger">*</span>
              </label>
              <input
                id="carto-relate-key"
                className="input mono"
                value={key}
                onChange={(e) => {
                  setKey(e.target.value.toUpperCase())
                  setKeyTouched(true)
                }}
              />
              {keyError ? <span className="field-error">{keyError}</span> : null}
              <span className="field-hint">{t('cartoRelateKeyHint')}</span>
            </div>
            {/* Près de la clé (ticket 77a0c330, décision 5). Le refus du serveur est dit dans
                la liste du haut (avec son porteur) : pas répété sous le champ. */}
            <TrigramField
              id="carto-relate-trigram"
              value={trigram}
              onChange={setTrigram}
              readOnly={false}
              objects={objects}
              ownRef={null}
              problems={[]}
            />
            {schema ? (
              <FoldedProperties
                schema={schema}
                settings={choice?.proprietes}
                icons={choice?.icones}
                values={properties}
                opened={opened}
                readOnly={false}
                problems={problems}
                onChange={setProperties}
                onOpen={(p) => setOpened((list) => [...list, p])}
              />
            ) : null}
            {choice && key ? (
              <p className="info-note small">
                {t('cartoRelateFile')} <span className="mono">{`cartographie/objets/${choice.slug}/${key.toLowerCase()}.yaml`}</span>
              </p>
            ) : null}
          </div>
        </div>
        <div className="row modal-foot carto-relate-foot">
          <span className="muted small">{t('cartoRelateDocLater')}</span>
          <button type="button" className="btn" onClick={onClose}>
            {t('cancelEdit')}
          </button>
          <BusyButton
            type="submit"
            className="btn btn-primary"
            busy={create.isPending}
            busyText={t('refSaveBusy')}
            disabled={!ready || createGesture.disabled}
            title={createGesture.reason ?? undefined}
          >
            {t('cartoRelateCreate')}
          </BusyButton>
        </div>
      </form>
    </div>
  )
}

/** Le libellé de l'attribut renseigné d'une relation (« écriture » pour un accès). */
function attributeLabel(
  choice: CartoRelationTypeChoice,
  properties: Props,
  byName: Map<string, CartoCatalog['types'][number]>,
): string {
  for (const a of byName.get(choice.archimate)?.attributes ?? []) {
    const label = a.values.find((v) => v.value === properties[a.name])?.label
    if (label) return label
  }
  return ''
}

function EndCard({
  label,
  name,
  keyValue,
  typeTitle,
  icon,
}: {
  label: string
  name: string
  keyValue: string
  typeTitle: string
  icon: string | undefined
}) {
  return (
    <div className="carto-end">
      <span className="carto-icon-tile carto-icon-tile-lg">{icon ? <ArchimateIcon svg={icon} className="archimate-icon-lg" /> : null}</span>
      <div className="carto-end-text">
        <span className="carto-filter-label">{label}</span>
        <strong>{name}</strong>
        <span className="mono muted small">{keyValue}</span>
      </div>
      <span className="mono muted small carto-end-type">{typeTitle}</span>
    </div>
  )
}
