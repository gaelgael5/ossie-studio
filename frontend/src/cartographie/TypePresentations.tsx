import { useMemo } from 'react'
import type { SetStateAction } from 'react'
import { useTranslation } from 'react-i18next'
import { useMutation, useQueries, useQuery, useQueryClient } from '@tanstack/react-query'
import { api } from '../apiClient'
import type { CartoPresentation, CartoPresentationColumn, CartoTreeLabelSpec, CartoTreemapSize } from '../apiClient'
import { errorMessages } from '../errors'
import { sameFormValue, useFormEdits } from '../formEdits'
import { useUnsaved } from '../referentiels/unsaved'
import { TYPE_SECTION_PREFIX } from './TypeDefinition'
import { BusyButton } from '../components/BusyButton'
import { ErrorList } from '../components/ErrorList'
import { EditsChangedElsewhere } from '../components/EditsChangedElsewhere'
import { IconButton } from '../components/IconButton'

// Présentation des objets reliés dans la fiche des objets d'un type (ticket 2db5c355,
// Gael : « ajouter une personnalisation d'affichage, choisir Chevron, choisir la
// relation et choisir la propriété qui les ordonne »). Enregistrée par son propre
// bouton (fichier d'extension du type), comme les étiquettes d'un type de relation.
// Chaque présentation peut porter un titre de bloc (ticket 99ea4fc6) ; vide, la fiche
// garde le titre du type de relation.

const MAX = 5
const MAX_TITLE = 80
// Colonnes d'un tableau, après celle du nom (ticket af5d4f3e).
const MAX_COLUMNS = 10
// Profondeur d'un arbre (ticket 1b8195c5) : 3 niveaux par défaut, 5 au plus.
const DEFAULT_DEPTH = 3
const MAX_DEPTH = 5
// Relations montrées en étiquettes sur les nœuds d'un arbre (ticket 1fb8fac3).
const MAX_TREE_LABELS = 2
// Texte d'une carte de capacités sans étiquette (ticket 92014f4f).
const MAX_EMPTY_TEXT = 80

type Row = CartoPresentation

type PropertyMap = Record<string, { title?: string; type?: unknown }>

function propertiesOf(document: unknown): [string, { title?: string; type?: unknown }][] {
  return Object.entries(((document as { properties?: PropertyMap }) ?? {}).properties ?? {})
}

/** Une propriété est-elle un nombre dans son schéma (taille d'un treemap) ? */
export function isNumeric(schema: { type?: unknown } | undefined): boolean {
  const kinds = Array.isArray(schema?.type) ? schema.type : [schema?.type]
  return kinds.some((k) => k === 'integer' || k === 'number')
}

/** Les propriétés qu'une présentation peut utiliser (ordre, colonnes d'un tableau) :
 * celles du type de relation, et celles des types d'objet montrés. Une propriété présente
 * dans plusieurs types d'objet n'est proposée qu'une fois, avec le titre du premier. */
export function usePropertyChoices(
  spaceId: string,
  branchId: string,
  relation: string,
  objectTypes: { slug: string; title: string }[],
) {
  const typeQuery = (slug: string) => ({
    queryKey: ['carto-type', spaceId, branchId, slug],
    queryFn: () => api.getCartoType(spaceId, branchId, slug),
    enabled: Boolean(slug),
  })
  const relationType = useQuery(typeQuery(relation))
  const objects = useQueries({ queries: objectTypes.map((ot) => typeQuery(ot.slug)) })
  const relationProps = propertiesOf(relationType.data?.document)
  const objectProps = new Map<string, string>()
  const numericProps = new Map<string, string>()
  objects.forEach((q, i) => {
    for (const [name, schema] of propertiesOf(q.data?.document)) {
      const label = `${schema?.title ?? name} (${objectTypes[i].title})`
      if (!objectProps.has(name)) objectProps.set(name, label)
      if (isNumeric(schema) && !numericProps.has(name)) numericProps.set(name, label)
    }
  })
  return { relationProps, objectProps, numericProps }
}

/** L'ordre : une propriété de la relation, ou de l'objet relié (Gael : « j'ai ajouté une
 * propriété sortValue dans l'objet target mais on ne la voit pas en choix »). La valeur
 * du choix est `relation:<nom>` ou `objet:<nom>`. */
function OrderSelect({
  spaceId,
  branchId,
  relation,
  objectTypes,
  value,
  rank,
  disabled,
  onChange,
}: {
  spaceId: string
  branchId: string
  relation: string
  /** Les types d'objet dont les propriétés peuvent ranger (ceux du filtre, sinon tous). */
  objectTypes: { slug: string; title: string }[]
  value: string
  rank: number
  disabled: boolean
  onChange: (value: string) => void
}) {
  const { t } = useTranslation()
  const { relationProps, objectProps } = usePropertyChoices(spaceId, branchId, relation, objectTypes)
  const known = !value || value === ':' || [...relationProps.map(([n]) => `relation:${n}`), ...[...objectProps.keys()].map((n) => `objet:${n}`)].includes(value)
  return (
    <select
      className="select"
      aria-label={t('cartoPresentationOrderOf', { rank })}
      value={value === ':' ? '' : value}
      disabled={disabled || !relation}
      onChange={(e) => onChange(e.target.value)}
    >
      <option value="">{t('cartoPresentationByName')}</option>
      {relationProps.length > 0 ? (
        <optgroup label={t('cartoPresentationOrderRelation')}>
          {relationProps.map(([name, schema]) => (
            <option key={name} value={`relation:${name}`}>
              {schema?.title ?? name}
            </option>
          ))}
        </optgroup>
      ) : null}
      {objectProps.size > 0 ? (
        <optgroup label={t('cartoPresentationOrderObject')}>
          {[...objectProps.entries()].map(([name, label]) => (
            <option key={name} value={`objet:${name}`}>
              {label}
            </option>
          ))}
        </optgroup>
      ) : null}
      {!known ? <option value={value}>{value.split(':')[1]}</option> : null}
    </select>
  )
}

/** Les colonnes d'un tableau (ticket af5d4f3e) : après celle du nom, des propriétés de la
 * relation ou de l'objet relié, dans l'ordre choisi (même choix que l'ordre). */
function ColumnsEditor({
  spaceId,
  branchId,
  relation,
  objectTypes,
  value,
  rank,
  disabled,
  onChange,
}: {
  spaceId: string
  branchId: string
  relation: string
  objectTypes: { slug: string; title: string }[]
  value: CartoPresentationColumn[]
  rank: number
  disabled: boolean
  onChange: (value: CartoPresentationColumn[]) => void
}) {
  const { t } = useTranslation()
  const { relationProps, objectProps } = usePropertyChoices(spaceId, branchId, relation, objectTypes)
  const labelOf = (c: CartoPresentationColumn) =>
    c.sur === 'relation'
      ? (relationProps.find(([n]) => n === c.propriete)?.[1]?.title ?? c.propriete)
      : (objectProps.get(c.propriete) ?? c.propriete)
  const taken = new Set(value.map((c) => `${c.sur}:${c.propriete}`))
  const move = (index: number, by: number) => {
    const next = [...value]
    const [moved] = next.splice(index, 1)
    next.splice(index + by, 0, moved)
    onChange(next)
  }
  return (
    <div className="stack carto-presentation-columns" role="group" aria-label={t('cartoPresentationColumnsOf', { rank })}>
      <div className="row carto-presentation-columns-list">
        <span className="muted small">{t('cartoPresentationColumnsHint')}</span>
        {value.map((c, i) => {
          const name = labelOf(c)
          return (
            <span key={`${c.sur}:${c.propriete}`} className="carto-prop-chip row">
              <span>{name}</span>
              {!disabled ? (
                <>
                  <IconButton icon="left" plain label={t('cartoPresentationColumnUp', { name })} disabled={i === 0} onClick={() => move(i, -1)} />
                  <IconButton
                    icon="right"
                    plain
                    label={t('cartoPresentationColumnDown', { name })}
                    disabled={i === value.length - 1}
                    onClick={() => move(i, 1)}
                  />
                  <IconButton
                    icon="remove"
                    plain
                    label={t('cartoPresentationColumnRemove', { name })}
                    onClick={() => onChange(value.filter((_c, j) => j !== i))}
                  />
                </>
              ) : null}
            </span>
          )
        })}
      </div>
      {!disabled ? (
        <select
          className="select"
          aria-label={t('cartoPresentationAddColumn')}
          value=""
          disabled={!relation || value.length >= MAX_COLUMNS}
          onChange={(e) => {
            const [sur, propriete] = e.target.value.split(':')
            if (propriete) onChange([...value, { sur: sur as CartoPresentationColumn['sur'], propriete }])
          }}
        >
          <option value="">{t('cartoPresentationAddColumn')}</option>
          {relationProps.some(([n]) => !taken.has(`relation:${n}`)) ? (
            <optgroup label={t('cartoPresentationOrderRelation')}>
              {relationProps
                .filter(([n]) => !taken.has(`relation:${n}`))
                .map(([name, schema]) => (
                  <option key={name} value={`relation:${name}`}>
                    {schema?.title ?? name}
                  </option>
                ))}
            </optgroup>
          ) : null}
          {[...objectProps.keys()].some((n) => !taken.has(`objet:${n}`)) ? (
            <optgroup label={t('cartoPresentationOrderObject')}>
              {[...objectProps.entries()]
                .filter(([n]) => !taken.has(`objet:${n}`))
                .map(([name, label]) => (
                  <option key={name} value={`objet:${name}`}>
                    {label}
                  </option>
                ))}
            </optgroup>
          ) : null}
        </select>
      ) : null}
    </div>
  )
}

/** Les étiquettes d'un arbre (ticket 1fb8fac3) : une deuxième et une troisième relation,
 * chacune avec son sens et son filtre par type d'objet, montrées sur chaque nœud. */
/** Une taille de treemap sans sa relation ou sa propriété ne s'enregistre pas. */
function sizeIncomplete(row: CartoPresentation): boolean {
  if (row.format !== 'treemap' || !row.taille) return false
  return row.taille.selon === 'nombre' ? !row.taille.relation : !row.taille.propriete
}

/** La taille des blocs d'un treemap (ticket faf9d73f) : identique, nombre d'objets reliés
 * par une relation (sens, objets comptés), ou une propriété numérique des objets montrés. */
function SizeEditor({
  spaceId,
  branchId,
  relationTypes,
  objectTypes,
  shownTypes,
  value,
  rank,
  disabled,
  onChange,
}: {
  spaceId: string
  branchId: string
  relationTypes: { slug: string; title: string }[]
  objectTypes: { slug: string; title: string }[]
  /** Les types d'objet montrés (ceux du filtre, sinon tous) : leurs propriétés numériques. */
  shownTypes: { slug: string; title: string }[]
  value: CartoTreemapSize | undefined
  rank: number
  disabled: boolean
  onChange: (value: CartoTreemapSize | undefined) => void
}) {
  const { t } = useTranslation()
  const { numericProps } = usePropertyChoices(spaceId, branchId, '', shownTypes)
  const by = value?.selon ?? ''
  return (
    <div className="row carto-tree-label-line carto-treemap-size" role="group" aria-label={t('cartoTreemapSizeOf', { rank })}>
      <select
        className="select"
        aria-label={t('cartoTreemapSizeByOf', { rank })}
        value={by}
        disabled={disabled}
        onChange={(e) =>
          onChange(
            e.target.value === 'nombre'
              ? { selon: 'nombre', relation: '', sens: 'sortantes' }
              : e.target.value === 'propriete'
                ? { selon: 'propriete', propriete: '' }
                : undefined,
          )
        }
      >
        <option value="">{t('cartoTreemapSizeBySame')}</option>
        <option value="nombre">{t('cartoTreemapSizeByCount')}</option>
        <option value="propriete">{t('cartoTreemapSizeByProperty')}</option>
      </select>
      {value?.selon === 'nombre' ? (
        <>
          <select
            className="select"
            aria-label={t('cartoTreemapSizeRelationOf', { rank })}
            value={value.relation}
            disabled={disabled}
            onChange={(e) => onChange({ ...value, relation: e.target.value })}
          >
            <option value="">{t('cartoPresentationChooseRelation')}</option>
            {relationTypes.map((rt) => (
              <option key={rt.slug} value={rt.slug}>
                {rt.title}
              </option>
            ))}
          </select>
          <select
            className="select carto-presentation-direction"
            aria-label={t('cartoTreemapSizeDirectionOf', { rank })}
            value={value.sens}
            disabled={disabled}
            onChange={(e) => onChange({ ...value, sens: e.target.value as 'sortantes' | 'entrantes' })}
          >
            <option value="sortantes">{t('cartoPresentationOutgoing')}</option>
            <option value="entrantes">{t('cartoPresentationIncoming')}</option>
          </select>
          <ObjectsFilter
            objectTypes={objectTypes}
            value={value.objets ?? []}
            rank={rank}
            disabled={disabled}
            label={t('cartoTreemapSizeObjectsOf', { rank })}
            onChange={(objets) => onChange({ ...value, objets })}
          />
        </>
      ) : null}
      {value?.selon === 'propriete' ? (
        <select
          className="select"
          aria-label={t('cartoTreemapSizePropertyOf', { rank })}
          value={value.propriete}
          disabled={disabled}
          onChange={(e) => onChange({ ...value, propriete: e.target.value })}
        >
          <option value="">{t('cartoTreemapSizeChooseProperty')}</option>
          {[...numericProps].map(([name, label]) => (
            <option key={name} value={name}>
              {label}
            </option>
          ))}
          {value.propriete && !numericProps.has(value.propriete) ? <option value={value.propriete}>{value.propriete}</option> : null}
        </select>
      ) : null}
    </div>
  )
}

/** La couleur des étiquettes d'une carte de capacités (ticket 91a0bb9c) : une propriété
 * des types d'objet étiquetés (ceux du filtre, sinon tous), ou aucune. */
function ColorBySelect({
  spaceId,
  branchId,
  objectTypes,
  value,
  label,
  disabled,
  onChange,
}: {
  spaceId: string
  branchId: string
  objectTypes: { slug: string; title: string }[]
  value: string
  /** Le nom accessible de la liste. */
  label: string
  disabled: boolean
  onChange: (value: string) => void
}) {
  const { t } = useTranslation()
  const { objectProps } = usePropertyChoices(spaceId, branchId, '', objectTypes)
  return (
    <select
      className="select"
      aria-label={label}
      value={value}
      disabled={disabled}
      onChange={(e) => onChange(e.target.value)}
    >
      <option value="">{t('cartoTreeLabelColorNone')}</option>
      {[...objectProps].map(([name, label]) => (
        <option key={name} value={name}>
          {label}
        </option>
      ))}
      {value && !objectProps.has(value) ? <option value={value}>{value}</option> : null}
    </select>
  )
}

function TreeLabelsEditor({
  spaceId,
  branchId,
  colorable,
  relationTypes,
  objectTypes,
  value,
  rank,
  disabled,
  onChange,
}: {
  spaceId: string
  branchId: string
  /** Carte de capacités : chaque ligne choisit aussi la couleur de ses étiquettes. */
  colorable: boolean
  relationTypes: { slug: string; title: string }[]
  objectTypes: { slug: string; title: string }[]
  value: CartoTreeLabelSpec[]
  rank: number
  disabled: boolean
  onChange: (value: CartoTreeLabelSpec[]) => void
}) {
  const { t } = useTranslation()
  const set = (index: number, patch: Partial<CartoTreeLabelSpec>) =>
    onChange(value.map((label, i) => (i === index ? { ...label, ...patch } : label)))
  return (
    <div className="stack carto-tree-labels" role="group" aria-label={t('cartoTreeLabelsOf', { rank })}>
      <span className="muted small">{t('cartoTreeLabels')}</span>
      {value.map((label, i) => {
        const n = i + 2
        return (
          <div key={i} className="row carto-tree-label-line">
            <select
              className="select"
              aria-label={t('cartoTreeLabelRelationOf', { n, rank })}
              value={label.relation}
              disabled={disabled}
              onChange={(e) => set(i, { relation: e.target.value })}
            >
              <option value="">{t('cartoPresentationChooseRelation')}</option>
              {relationTypes.map((rt) => (
                <option key={rt.slug} value={rt.slug}>
                  {rt.title}
                </option>
              ))}
            </select>
            <select
              className="select carto-presentation-direction"
              aria-label={t('cartoTreeLabelDirectionOf', { n, rank })}
              value={label.sens}
              disabled={disabled}
              onChange={(e) => set(i, { sens: e.target.value as CartoTreeLabelSpec['sens'] })}
            >
              <option value="sortantes">{t('cartoPresentationOutgoing')}</option>
              <option value="entrantes">{t('cartoPresentationIncoming')}</option>
            </select>
            <ObjectsFilter
              objectTypes={objectTypes}
              value={label.objets ?? []}
              rank={rank}
              disabled={disabled}
              label={t('cartoTreeLabelObjectsOf', { n, rank })}
              onChange={(objets) => set(i, { objets })}
            />
            {colorable ? (
              <ColorBySelect
                spaceId={spaceId}
                branchId={branchId}
                objectTypes={label.objets?.length ? objectTypes.filter((ot) => label.objets?.includes(ot.slug)) : objectTypes}
                value={label.couleur_par ?? ''}
                label={t('cartoTreeLabelColorOf', { n, rank })}
                disabled={disabled}
                onChange={(couleur_par) => set(i, { couleur_par: couleur_par || undefined })}
              />
            ) : null}
            {!disabled ? (
              <IconButton
                icon="remove"
                label={t('cartoTreeLabelRemove', { n, rank })}
                onClick={() => onChange(value.filter((_l, j) => j !== i))}
              />
            ) : null}
          </div>
        )
      })}
      {!disabled && value.length < MAX_TREE_LABELS ? (
        <div className="row">
          <button type="button" className="btn btn-sm" onClick={() => onChange([...value, { relation: '', sens: 'sortantes' }])}>
            {t('cartoTreeLabelAdd')}
          </button>
        </div>
      ) : null}
    </div>
  )
}

/** Le filtre sur les objets reliés : leurs types (ticket f827943f) ; aucun : tous. */
export function ObjectsFilter({
  objectTypes,
  value,
  rank,
  disabled,
  label,
  emptyText,
  onChange,
}: {
  objectTypes: { slug: string; title: string }[]
  value: string[]
  rank: number
  disabled: boolean
  /** Le nom accessible du choix ; défaut : celui du filtre de la présentation. */
  label?: string
  /** Le texte sans choix ; défaut : « tous ». */
  emptyText?: string
  onChange: (value: string[]) => void
}) {
  const { t } = useTranslation()
  return (
    <details className="carto-presentation-objects">
      <summary aria-label={label ?? t('cartoPresentationObjectsOf', { rank })}>
        {value.length === 0
          ? (emptyText ?? t('cartoPresentationObjectsAll'))
          : value.map((v) => objectTypes.find((ot) => ot.slug === v)?.title ?? v).join(', ')}
      </summary>
      <div className="stack">
        {objectTypes.map((ot) => (
          <label key={ot.slug} className="row">
            <input
              type="checkbox"
              checked={value.includes(ot.slug)}
              disabled={disabled}
              onChange={(e) => onChange(e.target.checked ? [...value, ot.slug] : value.filter((v) => v !== ot.slug))}
            />
            {ot.title}
          </label>
        ))}
      </div>
    </details>
  )
}

export function TypePresentations({
  spaceId,
  branchId,
  slug,
  saved,
  relationTypes,
  objectTypes,
  readOnly,
}: {
  spaceId: string
  branchId: string
  slug: string
  saved: CartoPresentation[]
  /** Les types de relation de l'espace (slug, titre). */
  relationTypes: { slug: string; title: string }[]
  /** Les types d'objet de l'espace (filtre `objets`, ordre sur l'objet relié). */
  objectTypes: { slug: string; title: string }[]
  readOnly: boolean
}) {
  const { t } = useTranslation()
  const queryClient = useQueryClient()
  // La liste en cours est gardée à part de la lecture (`useFormEdits`, cause B du ticket
  // a4bc300a) : une relecture du type ne la remplace plus ; si la présentation a changé
  // ailleurs pendant qu'on la modifie, l'avis de la page d'un type le dit.
  const read = useMemo(() => ({ rows: saved }), [saved])
  const form = useFormEdits(read)
  const rows = form.values.rows
  const setRows = (next: SetStateAction<Row[]>) => form.set('rows', next)
  const clean = (list: Row[]) =>
    list.map((r) => ({
      format: r.format,
      relation: r.relation,
      sens: r.sens,
      ...(r.ordre ? { ordre: r.ordre, ...(r.ordre_sur === 'objet' ? { ordre_sur: 'objet' as const } : {}) } : {}),
      ...(r.objets?.length ? { objets: r.objets } : {}),
      ...(r.titre?.trim() ? { titre: r.titre.trim() } : {}),
      ...(r.format === 'tableau' && r.colonnes?.length ? { colonnes: r.colonnes } : {}),
      ...(r.format === 'arbre' ? { profondeur: r.profondeur ?? DEFAULT_DEPTH } : {}),
      ...((r.format === 'arbre' || r.format === 'capacites') && r.etiquettes?.length
        ? {
            etiquettes: r.etiquettes.map((e) => ({
              relation: e.relation,
              sens: e.sens,
              ...(e.objets?.length ? { objets: e.objets } : {}),
              ...(r.format === 'capacites' && e.couleur_par ? { couleur_par: e.couleur_par } : {}),
            })),
          }
        : {}),
      ...(r.format === 'capacites' && r.texte_sans_etiquette?.trim() ? { texte_sans_etiquette: r.texte_sans_etiquette.trim() } : {}),
      ...(r.format === 'treemap' && r.taille
        ? {
            taille:
              r.taille.selon === 'nombre'
                ? { selon: 'nombre' as const, relation: r.taille.relation, sens: r.taille.sens, ...(r.taille.objets?.length ? { objets: r.taille.objets } : {}) }
                : { selon: 'propriete' as const, propriete: r.taille.propriete },
          }
        : {}),
      ...(r.format === 'treemap' && r.texte_sans_valeur?.trim() ? { texte_sans_valeur: r.texte_sans_valeur.trim() } : {}),
      ...(r.format === 'treemap' && r.couleur_par ? { couleur_par: r.couleur_par } : {}),
    }))
  const dirty = JSON.stringify(clean(rows)) !== JSON.stringify(clean(saved))
  const save = useMutation({
    mutationFn: async () => {
      const sent = form.sending()
      await api.saveCartoPresentations(spaceId, branchId, slug, clean(sent.rows ?? saved))
      return sent
    },
    onSuccess: async (sent) => {
      await Promise.all(
        [['carto-type'], ['carto-object'], ['draft'], ['draftChanges']].map((queryKey) => queryClient.invalidateQueries({ queryKey })),
      )
      form.settle(sent)
    },
  })
  // Comparées nettoyées, comme à l'enregistrement : la relecture de ce qu'on vient d'envoyer
  // ne passe pas pour une écriture faite ailleurs.
  const changedElsewhere = form.edited('rows') && !sameFormValue(clean(form.base('rows')), clean(saved))
  const incomplete = rows.some((r) => !r.relation || (r.etiquettes ?? []).some((e) => !e.relation) || sizeIncomplete(r))
  // Garde de sortie (ticket 2 de l'epic « Ne jamais perdre une saisie ») : la page d'un type
  // demande avant de quitter une saisie non enregistrée de cette section.
  useUnsaved(
    `${TYPE_SECTION_PREFIX}presentations`,
    { label: t('cartoPresentationsTitle'), dirty: !readOnly && dirty, saveable: !incomplete },
    () => save.mutateAsync(),
    form.discard,
  )
  const update = (index: number, patch: Partial<Row>) =>
    setRows((list) => list.map((row, i) => (i === index ? { ...row, ...patch } : row)))
  return (
    <section className="panel stack carto-labels" aria-label={t('cartoPresentationsTitle')}>
      <div className="carto-detail-title">{t('cartoPresentationsTitle')}</div>
      <p className="muted small">{t('cartoPresentationsHint')}</p>
      <EditsChangedElsewhere
        show={changedElsewhere && !readOnly && !save.isPending}
        message={t('cartoTypeChangedElsewhere')}
        onReload={form.discard}
      />
      {rows.length === 0 ? <p className="empty-note">{t('cartoPresentationsNone')}</p> : null}
      <ol className="stack carto-labels-list">
        {rows.map((row, index) => {
          const rank = index + 1
          return (
            <li key={index} className="row carto-labels-row">
              <span className="pill">{rank}</span>
              <select
                className="select carto-presentation-format"
                aria-label={t('cartoPresentationFormatOf', { rank })}
                value={row.format}
                disabled={readOnly}
                onChange={(e) => update(index, { format: e.target.value as Row['format'] })}
              >
                <option value="chevrons">{t('cartoPresentationChevrons')}</option>
                <option value="tableau">{t('cartoPresentationTable')}</option>
                <option value="arbre">{t('cartoPresentationTree')}</option>
                <option value="capacites">{t('cartoPresentationCapabilities')}</option>
                <option value="treemap">{t('cartoPresentationTreemap')}</option>
              </select>
              <select
                className="select"
                aria-label={t('cartoPresentationRelationOf', { rank })}
                value={row.relation}
                disabled={readOnly}
                onChange={(e) => update(index, { relation: e.target.value, ordre: '', colonnes: [] })}
              >
                <option value="">{t('cartoPresentationChooseRelation')}</option>
                {relationTypes.map((rt) => (
                  <option key={rt.slug} value={rt.slug}>
                    {rt.title}
                  </option>
                ))}
              </select>
              <select
                className="select carto-presentation-direction"
                aria-label={t('cartoPresentationDirectionOf', { rank })}
                value={row.sens}
                disabled={readOnly}
                onChange={(e) => update(index, { sens: e.target.value as Row['sens'] })}
              >
                <option value="sortantes">{t('cartoPresentationOutgoing')}</option>
                <option value="entrantes">{t('cartoPresentationIncoming')}</option>
              </select>
              <ObjectsFilter
                objectTypes={objectTypes}
                value={row.objets ?? []}
                rank={rank}
                disabled={readOnly}
                onChange={(objets) => update(index, { objets })}
              />
              <OrderSelect
                spaceId={spaceId}
                branchId={branchId}
                relation={row.relation}
                objectTypes={row.objets?.length ? objectTypes.filter((ot) => row.objets!.includes(ot.slug)) : objectTypes}
                value={row.ordre ? `${row.ordre_sur ?? 'relation'}:${row.ordre}` : ''}
                rank={rank}
                disabled={readOnly}
                onChange={(choice) => {
                  const [on, name] = choice ? choice.split(':') : ['relation', '']
                  update(index, { ordre: name, ordre_sur: on as Row['ordre_sur'] })
                }}
              />
              {row.format === 'arbre' ? (
                <label className="row carto-presentation-depth">
                  <span className="muted small">{t('cartoPresentationDepth')}</span>
                  <input
                    type="number"
                    className="input"
                    aria-label={t('cartoPresentationDepthOf', { rank })}
                    min={1}
                    max={MAX_DEPTH}
                    value={row.profondeur ?? DEFAULT_DEPTH}
                    disabled={readOnly}
                    onChange={(e) => update(index, { profondeur: Number(e.target.value) })}
                  />
                </label>
              ) : null}
              {row.format === 'capacites' ? (
                <input
                  className="input carto-presentation-empty-text"
                  aria-label={t('cartoPresentationEmptyTextOf', { rank })}
                  placeholder={t('cartoCapEmptyDefault')}
                  maxLength={MAX_EMPTY_TEXT}
                  value={row.texte_sans_etiquette ?? ''}
                  disabled={readOnly}
                  onChange={(e) => update(index, { texte_sans_etiquette: e.target.value })}
                />
              ) : null}
              {row.format === 'treemap' ? (
                <>
                  <input
                    className="input carto-presentation-empty-text"
                    aria-label={t('cartoTreemapEmptyTextOf', { rank })}
                    placeholder={t('cartoCapEmptyDefault')}
                    maxLength={MAX_EMPTY_TEXT}
                    value={row.texte_sans_valeur ?? ''}
                    disabled={readOnly}
                    onChange={(e) => update(index, { texte_sans_valeur: e.target.value })}
                  />
                  <SizeEditor
                    spaceId={spaceId}
                    branchId={branchId}
                    relationTypes={relationTypes}
                    objectTypes={objectTypes}
                    shownTypes={row.objets?.length ? objectTypes.filter((ot) => row.objets!.includes(ot.slug)) : objectTypes}
                    value={row.taille}
                    rank={rank}
                    disabled={readOnly}
                    onChange={(taille) => update(index, { taille })}
                  />
                  <ColorBySelect
                    spaceId={spaceId}
                    branchId={branchId}
                    objectTypes={row.objets?.length ? objectTypes.filter((ot) => row.objets!.includes(ot.slug)) : objectTypes}
                    value={row.couleur_par ?? ''}
                    label={t('cartoTreemapColorOf', { rank })}
                    disabled={readOnly}
                    onChange={(couleur_par) => update(index, { couleur_par: couleur_par || undefined })}
                  />
                </>
              ) : null}
              {row.format === 'arbre' || row.format === 'capacites' ? (
                <TreeLabelsEditor
                  spaceId={spaceId}
                  branchId={branchId}
                  colorable={row.format === 'capacites'}
                  relationTypes={relationTypes}
                  objectTypes={objectTypes}
                  value={row.etiquettes ?? []}
                  rank={rank}
                  disabled={readOnly}
                  onChange={(etiquettes) => update(index, { etiquettes })}
                />
              ) : null}
              {row.format === 'tableau' ? (
                <ColumnsEditor
                  spaceId={spaceId}
                  branchId={branchId}
                  relation={row.relation}
                  objectTypes={row.objets?.length ? objectTypes.filter((ot) => row.objets!.includes(ot.slug)) : objectTypes}
                  value={row.colonnes ?? []}
                  rank={rank}
                  disabled={readOnly}
                  onChange={(colonnes) => update(index, { colonnes })}
                />
              ) : null}
              <input
                className="input carto-presentation-title"
                aria-label={t('cartoPresentationTitleOf', { rank })}
                placeholder={relationTypes.find((rt) => rt.slug === row.relation)?.title ?? t('cartoPresentationTitlePlaceholder')}
                maxLength={MAX_TITLE}
                value={row.titre ?? ''}
                disabled={readOnly}
                onChange={(e) => update(index, { titre: e.target.value })}
              />
              {!readOnly ? (
                <IconButton
                  icon="remove"
                  label={t('cartoPresentationRemove', { rank })}
                  onClick={() => setRows((list) => list.filter((_r, i) => i !== index))}
                />
              ) : null}
            </li>
          )
        })}
      </ol>
      <ErrorList messages={save.error ? errorMessages(t, save.error) : []} />
      {!readOnly ? (
        <div className="row">
          <button
            type="button"
            className="btn btn-sm"
            disabled={rows.length >= MAX}
            onClick={() => setRows((list) => [...list, { format: 'chevrons', relation: '', sens: 'sortantes' }])}
          >
            {t('cartoPresentationAdd')}
          </button>
          <BusyButton
            type="button"
            className="btn btn-primary btn-sm"
            busy={save.isPending}
            busyText={t('cartoLabelsSaveBusy')}
            disabled={!dirty || incomplete}
            onClick={() => save.mutate()}
          >
            {t('cartoPresentationsSave')}
          </BusyButton>
          {dirty ? (
            <button type="button" className="btn btn-sm" onClick={form.discard}>
              {t('cancel')}
            </button>
          ) : null}
        </div>
      ) : null}
    </section>
  )
}
