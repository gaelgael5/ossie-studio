import { useMemo, useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { api } from '../apiClient'
import type { CartoConnectChoices, CartoRef, CartoRelationTypeChoice } from '../apiClient'
import { errorMessages } from '../errors'
import { ErrorList } from '../components/ErrorList'
import { IconButton } from '../components/IconButton'
import type { FieldProblems } from '../referentiels/ValuePanel'
import { asciiLower } from '../slug'
import { FoldedProperties, missingRequired } from './FoldedProperties'
import { GeneratedKeyField, useKeyRuleActive } from './GeneratedKey'
import type { Props } from './FoldedProperties'
import { keyFromName } from './RelateDialog'
import type { AllowedRelationType, ConnectResult } from './urbanArchimate'
import { CREATE, cartoKind, gestureState, useKindRights, useKindRightsReady } from '../kindRights'

// La fenêtre « Relier » du diagramme d'un modèle (ticket b7e31e48, Gael : « avant de partir
// sur la création je voudrais qu'il propose de créer ou de reprendre une relation
// existante, avec une fenêtre de recherche »). urban-archimate 0.2.0 confie le geste à
// Ossie (délégué `connect`) et n'ouvre plus son panneau : une seule grille de propriétés,
// celle d'Ossie. Deux parties :
// - les relations existantes de la source vers la cible (sens tiré seulement, bug b064d1cb) : on coche celles à
//   afficher ; celles déjà posées dans la vue sont cochées et grisées ;
// - une nouvelle relation : type permis, clé proposée, nom, propriétés. Rien n'est écrit
//   ici : le composant la range dans `nouvellesRelations`, écrites à l'enregistrement.
// « Nouvelle relation » offre aussi une « Maquette » (ticket ba4d7bd9, Gael 17/12/2026) : un
// lien dessiné seulement, interne au diagramme, rendu au composant dans `generique`. Ses
// droits sont ceux du modèle, pas ceux de la cartographie : sans droit de créer une relation
// dans la cartographie, la maquette reste possible à qui peut écrire le modèle.
// Identifiants générés (ticket 51f4a51c, décision 4 de Gael du 11/12/2026 : « les relations
// dessinées dans un diagramme ArchiMate suivent la règle d'identifiant du type ») : pour un
// type à règle active, la clé ne se saisit pas, comme dans « Relier » de la fiche. Le contrat
// du composant exige pourtant une clé dès maintenant : une clé provisoire lui est donnée, et
// signalée à la page (`provisional`), qui la nomme au serveur ; la vraie est calculée à
// l'enregistrement du modèle. Rien n'est tiré à l'ouverture : l'aperçu montre un numéro fictif.

const KEY_FORMAT = /^[A-Z0-9]+(?:-[A-Z0-9]+)*$/

interface DialogProps {
  spaceId: string
  branchId: string
  slug: string
  /** Les deux objets reliés (`type/CLÉ`), dans le sens du geste. */
  source: CartoRef
  target: CartoRef
  /** Les clés des relations déjà posées dans la vue courante. */
  placed: ReadonlySet<string>
  /** Les clés des relations nouvelles pas encore enregistrées (une clé ne se reprend pas). */
  pending: ReadonlySet<string>
  /** Le droit d'écrire le modèle (le `canWrite` de la page) : seul requis par la maquette. */
  canWriteModel: boolean
  /** `provisional` : la clé donnée à une nouvelle relation d'un type à règle active, à
   *  remplacer par celle de la règle à l'enregistrement (ticket 51f4a51c). */
  onResolve: (result: ConnectResult | null, provisional?: { key: string; type: string }) => void
}

type NewKind = 'carto' | 'maquette'

/** Le type d'un objet à partir de sa référence `type/CLÉ`. */
function typeOfRef(ref: CartoRef): string {
  return ref.split('/', 1)[0]
}

function capitalize(text: string): string {
  return text ? text[0].toUpperCase() + text.slice(1) : text
}

/** Les schémas et blocs de règles des types en jeu, pour le composant. */
function typesFor(choices: CartoConnectChoices, slugs: string[], fallback?: CartoRelationTypeChoice) {
  const paths = new Set(slugs.map((s) => `cartographie/types/${s}.schema.yaml`))
  const schemasType = choices.schemasType.filter((s) => paths.has(s.chemin))
  if (fallback && !schemasType.some((s) => s.chemin === `cartographie/types/${fallback.slug}.schema.yaml`)) {
    schemasType.push({ chemin: `cartographie/types/${fallback.slug}.schema.yaml`, data: fallback.type_schema })
  }
  const regles = choices.regles.filter((r) => slugs.includes(String(r.type)))
  return { schemasType, regles }
}

export function ConnectDialog({
  spaceId,
  branchId,
  slug,
  source,
  target,
  placed,
  pending,
  canWriteModel,
  onResolve,
}: DialogProps) {
  const { t } = useTranslation()
  const [search, setSearch] = useState('')
  const [checked, setChecked] = useState<Set<string>>(() => new Set())
  const [choice, setChoice] = useState<CartoRelationTypeChoice | null>(null)
  const [key, setKey] = useState('')
  const [keyTouched, setKeyTouched] = useState(false)
  const [name, setName] = useState('')
  const [nameTouched, setNameTouched] = useState(false)
  const [properties, setProperties] = useState<Props>({})
  const [opened, setOpened] = useState<string[]>([])
  const [kind, setKind] = useState<NewKind | null>(null)
  const [mockChoice, setMockChoice] = useState<AllowedRelationType | null>(null)
  const [mockName, setMockName] = useState('')
  const choicesQuery = useQuery({
    queryKey: ['carto-model-connect', spaceId, branchId, slug, source, target],
    queryFn: () => api.getCartoModelConnect(spaceId, branchId, slug, source, target),
  })
  const catalog = useQuery({
    queryKey: ['carto-catalog'],
    queryFn: () => api.getCartoCatalog(spaceId, branchId),
    staleTime: Infinity,
  })
  const choices = choicesQuery.data
  // Droit « créer » sur chaque type de relation (ticket e33f145d) : un type interdit reste
  // affiché, grisé avec la raison au survol (Gael, 06/12/2026 : griser, pas masquer).
  const can = useKindRights(spaceId)
  const rightsReady = useKindRightsReady(spaceId)
  const gesture = (ty: CartoRelationTypeChoice) => gestureState(t, { allowed: can(cartoKind(ty.slug, true), CREATE) })
  // Un seul type de relation permis : coché d'office (Gael, 01/12), une fois — s'il peut
  // être créé.
  const [defaulted, setDefaulted] = useState(false)
  if (!defaulted && !choice && choices && choices.permises.types.length === 1 && !gesture(choices.permises.types[0]).disabled) {
    setDefaulted(true)
    setChoice(choices.permises.types[0])
  }
  // La partie « Relation de la cartographie » n'a de sens que si un type au moins peut être
  // créé ; sinon elle est grisée et la maquette est proposée d'office (ticket ba4d7bd9).
  const cartoTypes = choices?.permises.types ?? []
  const cartoGesture = gestureState(t, { allowed: cartoTypes.some((ty) => !gesture(ty).disabled) })
  const cartoReason = !cartoGesture.disabled ? null : cartoTypes.length === 0 ? t('cartoRelateNone') : t('cartoConnectNoCartoRight')
  const mockGesture = gestureState(t, { allowed: canWriteModel })
  const mockReason = mockGesture.disabled ? t('cartoConnectNoModelRight') : null
  // Le choix par défaut attend les droits : décidé pendant leur lecture, il tomberait
  // toujours sur la maquette (rien n'est permis tant que `/kind-rights` n'a pas répondu).
  const defaultKind: NewKind | null =
    !choices || !rightsReady ? null : cartoGesture.disabled && !mockGesture.disabled ? 'maquette' : 'carto'
  const newKind = kind ?? defaultKind
  // Les types d'un lien dessiné : la même source que le délégué `allowedGenericRelations`
  // (la règle effective entre les types des deux bouts), lue seulement si la maquette est choisie.
  const mockQuery = useQuery({
    queryKey: ['carto-model-generic-links', spaceId, branchId, slug, typeOfRef(source), typeOfRef(target)],
    queryFn: () => api.listCartoModelGenericLinks(spaceId, branchId, slug, typeOfRef(source), typeOfRef(target)),
    enabled: newKind === 'maquette',
  })
  const mockTypes: AllowedRelationType[] = mockQuery.data?.types ?? []
  // Un seul type permis : coché d'office, comme pour la cartographie.
  const shownMock = mockChoice ?? (mockTypes.length === 1 ? mockTypes[0] : null)
  const byName = useMemo(() => new Map((catalog.data?.types ?? []).map((ty) => [ty.name, ty])), [catalog.data])
  const taken = useMemo(() => {
    const keys = new Set(pending)
    for (const [type, list] of Object.entries(choices?.cles ?? {})) {
      if (!choice || type === choice.slug) list.forEach((k) => keys.add(k))
    }
    return keys
  }, [choices, choice, pending])
  // Ticket 51f4a51c : la règle d'identifiant du type choisi, lue comme dans la fiche.
  const ruleActive = useKeyRuleActive(spaceId, branchId, choice?.slug)
  const generated = ruleActive === true
  // Toutes les clés connues, quel que soit le type : la clé provisoire est remplacée partout
  // où le modèle la cite, elle ne doit donc désigner aucune autre relation.
  const allTaken = useMemo(() => {
    const keys = new Set([...pending, ...placed])
    for (const list of Object.values(choices?.cles ?? {})) list.forEach((k) => keys.add(k))
    return keys
  }, [choices, pending, placed])
  // Clé et nom proposés tant que la personne ne les a pas saisis.

  const verb = choice ? (byName.get(choice.archimate)?.verbs?.out ?? choice.title) : ''
  const shownName = nameTouched || !choices || !choice ? name : capitalize(`${verb} ${choices.cible.nom}`)
  // La clé suit le nom (règle commune, bug 59039146) tant qu'elle n'a pas été saisie.
  const shownKey = keyTouched || !choices ? key : keyFromName(shownName, taken)

  const needle = asciiLower(search.trim())
  const existing = (choices?.existantes ?? []).filter(
    (e) => !needle || asciiLower(`${e.nom} ${e.cle} ${e.type_title}`).includes(needle),
  )
  const toShow = (choices?.existantes ?? []).filter((e) => checked.has(e.cle) && !placed.has(e.cle))
  const keyError = generated || !shownKey
    ? null
    : !KEY_FORMAT.test(shownKey)
      ? t('cartoKeyFormat')
      : taken.has(shownKey)
        ? t('cartoKeyTaken')
        : null
  const schema = choice?.object_schema ?? null
  const missing = missingRequired(schema, properties)
  const ready = Boolean(
    choices &&
      choice &&
      !gesture(choice).disabled &&
      ruleActive !== undefined &&
      (generated || (shownKey && !keyError)) &&
      shownName.trim() &&
      missing.length === 0,
  )
  // Gael, 06/12/2026 (ticket fb3e6ee5) : le verrou ne fige pas l'objet dans le diagramme,
  // mais créer une relation qui touche un objet verrouillé est grisé, avec la raison au
  // survol (le serveur la refuserait en 403) ; reprendre une relation existante reste libre.
  const lockedEnds = choices?.verrouillees ?? []
  const lockedHint = lockedEnds.length > 0 ? t('cartoConnectLockedEnds', { ends: lockedEnds.join(', ') }) : undefined
  // Le bouton « Créer » combine les deux raisons de griser (ticket e33f145d) : verrou, puis
  // droit « créer » sur le type choisi.
  const createGesture = gestureState(t, { allowed: !choice || !gesture(choice).disabled, locked: lockedHint })
  const problems: FieldProblems = new Map()

  const show = () => {
    if (!choices || toShow.length === 0) return
    onResolve({
      relations: toShow.map((e) => e.objet),
      ...typesFor(choices, [...new Set(toShow.map((e) => e.type))]),
    })
  }
  const create = () => {
    if (!choices || !choice || !ready || createGesture.disabled) return
    // La clé provisoire suit le nom, libre parmi toutes les clés connues : si la règle était
    // coupée avant l'enregistrement, le serveur la garderait comme une clé saisie.
    const cle = generated ? keyFromName(shownName, allTaken) || 'RELATION' : shownKey
    const data: Record<string, unknown> = {
      cle,
      type: choice.slug,
      nom: shownName.trim(),
      source: choices.source.cle,
      cible: choices.cible.cle,
    }
    if (Object.keys(properties).length > 0) data.proprietes = properties
    onResolve(
      { relations: [{ data }], ...typesFor(choices, [choice.slug], choice) },
      generated ? { key: cle, type: choice.slug } : undefined,
    )
  }
  const draw = () => {
    if (!shownMock || mockGesture.disabled) return
    const nom = mockName.trim()
    onResolve({ generique: { type: shownMock.type, archimate: shownMock.archimate, ...(nom ? { nom } : {}) } })
  }
  const toggle = (cle: string) =>
    setChecked((current) => {
      const next = new Set(current)
      if (next.has(cle)) next.delete(cle)
      else next.add(cle)
      return next
    })
  const title = choices
    ? t('cartoConnectTitle', { source: choices.source.nom, target: choices.cible.nom })
    : t('cartoConnectTitleShort')
  return (
    <div className="dialog-backdrop">
      <div role="dialog" aria-label={t('cartoConnectTitleShort')} className="panel dialog-panel dialog-wide stack">
        <div className="row dialog-head">
          <h2>{title}</h2>
          <IconButton icon="close" label={t('close')} onClick={() => onResolve(null)} />
        </div>
        <ErrorList messages={choicesQuery.error ? errorMessages(t, choicesQuery.error) : []} />
        {choicesQuery.isLoading ? <p className="muted">{t('loading')}</p> : null}
        {choices ? (
          <div className="carto-add">
            <section className="stack" aria-label={t('cartoConnectExisting')}>
              <h3 className="carto-detail-title">{t('cartoConnectExisting')}</h3>
              <input
                type="search"
                className="input"
                aria-label={t('cartoConnectSearch')}
                placeholder={t('cartoConnectSearch')}
                value={search}
                onChange={(e) => setSearch(e.target.value)}
              />
              {choices.existantes.length === 0 ? <p className="muted">{t('cartoConnectNone')}</p> : null}
              <ul className="carto-connect-list">
                {existing.map((e) => {
                  const already = placed.has(e.cle)
                  const [from, to] =
                    e.sens === 'direct' ? [choices.source.nom, choices.cible.nom] : [choices.cible.nom, choices.source.nom]
                  return (
                    <li key={e.ref}>
                      <label className={`carto-choice${already ? ' disabled' : ''}`}>
                        <input
                          type="checkbox"
                          checked={already || checked.has(e.cle)}
                          disabled={already}
                          onChange={() => toggle(e.cle)}
                        />
                        <span>
                          <strong>{e.nom}</strong>
                          <span className="muted small carto-choice-def">
                            {`${e.cle} · ${e.type_title} · ${from} → ${to}`}
                            {already ? ` · ${t('cartoConnectPlaced')}` : ''}
                          </span>
                        </span>
                      </label>
                    </li>
                  )
                })}
              </ul>
              <div className="row">
                <button type="button" className="btn btn-primary" disabled={toShow.length === 0} onClick={show}>
                  {t('cartoConnectShow')}
                </button>
              </div>
            </section>
            <section className="stack" aria-label={t('cartoConnectNew')}>
              <h3 className="carto-detail-title">{t('cartoConnectNew')}</h3>
              <div className="stack" role="radiogroup" aria-label={t('cartoConnectNewKind')}>
                <label
                  className={`carto-choice${newKind === 'carto' ? ' active' : ''}${cartoGesture.disabled ? ' disabled' : ''}`}
                  title={cartoReason ?? undefined}
                >
                  <input
                    type="radio"
                    name="carto-connect-kind"
                    checked={newKind === 'carto'}
                    disabled={cartoGesture.disabled}
                    onChange={() => setKind('carto')}
                  />
                  <span>
                    <strong>{t('cartoConnectKindCarto')}</strong>
                    <span className="muted small carto-choice-def">{cartoReason ?? t('cartoConnectKindCartoDef')}</span>
                  </span>
                </label>
                <label
                  className={`carto-choice${newKind === 'maquette' ? ' active' : ''}${mockGesture.disabled ? ' disabled' : ''}`}
                  title={mockReason ?? undefined}
                >
                  <input
                    type="radio"
                    name="carto-connect-kind"
                    checked={newKind === 'maquette'}
                    disabled={mockGesture.disabled}
                    onChange={() => setKind('maquette')}
                  />
                  <span>
                    <strong>{t('cartoConnectKindMockup')}</strong>
                    <span className="muted small carto-choice-def">{mockReason ?? t('cartoConnectKindMockupDef')}</span>
                  </span>
                </label>
              </div>
              {newKind === 'maquette' ? (
                <>
                  <ErrorList messages={mockQuery.error ? errorMessages(t, mockQuery.error) : []} />
                  {mockQuery.isLoading ? <p className="muted">{t('loading')}</p> : null}
                  {mockQuery.isSuccess && mockTypes.length === 0 ? (
                    <p className="empty-note">{t('cartoConnectMockupNone')}</p>
                  ) : null}
                  <div className="stack" role="radiogroup" aria-label={t('cartoConnectMockupTypes')}>
                    {mockTypes.map((ty) => (
                      <label
                        key={`${ty.type}/${ty.archimate}`}
                        className={`carto-choice${shownMock === ty ? ' active' : ''}`}
                      >
                        <input
                          type="radio"
                          name="carto-connect-mockup-type"
                          checked={shownMock === ty}
                          onChange={() => setMockChoice(ty)}
                        />
                        <span>
                          <strong>{ty.libelle || ty.type}</strong>
                          <span className="muted small carto-choice-def">{byName.get(ty.archimate)?.definition}</span>
                        </span>
                      </label>
                    ))}
                  </div>
                  <div className="field">
                    <label className="field-label" htmlFor="carto-connect-mockup-name">
                      {t('cartoConnectMockupLabel')}
                    </label>
                    <input
                      id="carto-connect-mockup-name"
                      className="input"
                      value={mockName}
                      onChange={(e) => setMockName(e.target.value)}
                    />
                  </div>
                  <p className="info-note small">{t('cartoConnectMockupHint')}</p>
                  <div className="row">
                    <button
                      type="button"
                      className="btn btn-primary"
                      disabled={!shownMock || mockGesture.disabled}
                      title={mockReason ?? undefined}
                      onClick={draw}
                    >
                      {t('cartoConnectDraw')}
                    </button>
                  </div>
                </>
              ) : null}
              {newKind === 'carto' ? (
                <>
                  {/* Les types permis viennent avec la réponse de `relier` (ticket 520e0dd8) :
                      un seul appel, une seule lecture de la cartographie côté serveur. */}
                  {choices && choices.permises.types.length === 0 ? <p className="empty-note">{t('cartoRelateNone')}</p> : null}
                  <div className="stack" role="radiogroup" aria-label={t('cartoRelateStepType')}>
                    {(choices?.permises.types ?? []).map((ty) => {
                      const state = gesture(ty)
                      return (
                      <label
                        key={ty.slug}
                        className={`carto-choice${choice?.slug === ty.slug ? ' active' : ''}${state.disabled ? ' disabled' : ''}`}
                        title={state.reason ?? undefined}
                      >
                        <input
                          type="radio"
                          name="carto-connect-type"
                          checked={choice?.slug === ty.slug}
                          disabled={state.disabled}
                          onChange={() => {
                            setChoice(ty)
                            setProperties({})
                            setOpened([])
                          }}
                        />
                        <span>
                          <strong>{ty.title}</strong>
                          <span className="muted small carto-choice-def">{ty.definition || byName.get(ty.archimate)?.definition}</span>
                        </span>
                      </label>
                      )
                    })}
                  </div>
                  <div className="field">
                    <label className="field-label" htmlFor="carto-connect-name">
                      {t('cartoName')} <span className="text-danger">*</span>
                    </label>
                    <input
                      id="carto-connect-name"
                      className="input"
                      value={shownName}
                      onChange={(e) => {
                        setName(e.target.value)
                        setNameTouched(true)
                      }}
                    />
                  </div>
                  <div className="field">
                    <label className="field-label" htmlFor="carto-connect-key">
                      {t('cartoKey')} {generated ? '🔒' : <span className="text-danger">*</span>}
                    </label>
                    {generated && choice ? (
                      <GeneratedKeyField
                        id="carto-connect-key"
                        spaceId={spaceId}
                        branchId={branchId}
                        typeSlug={choice.slug}
                        draft={{ name: shownName.trim(), properties, source, target }}
                      />
                    ) : (
                      <>
                        <input
                          id="carto-connect-key"
                          className="input mono"
                          value={shownKey}
                          onChange={(e) => {
                            setKey(e.target.value.toUpperCase())
                            setKeyTouched(true)
                          }}
                        />
                        {keyError ? <span className="field-error">{keyError}</span> : null}
                      </>
                    )}
                  </div>
                  {schema ? (
                    <FoldedProperties
                      schema={schema}
                      values={properties}
                      opened={opened}
                      readOnly={false}
                      problems={problems}
                      onChange={setProperties}
                      onOpen={(p) => setOpened((list) => [...list, p])}
                    />
                  ) : null}
                  <p className="info-note small">{t('cartoConnectNewHint')}</p>
                  <div className="row">
                    <button
                      type="button"
                      className="btn btn-primary"
                      disabled={!ready || createGesture.disabled}
                      title={createGesture.reason ?? undefined}
                      onClick={create}
                    >
                      {t('cartoConnectCreate')}
                    </button>
                  </div>
                </>
              ) : null}
            </section>
          </div>
        ) : null}
        <div className="row modal-foot">
          <button type="button" className="btn" onClick={() => onResolve(null)}>
            {t('cancelEdit')}
          </button>
        </div>
      </div>
    </div>
  )
}
