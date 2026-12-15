import { useMemo, useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import type { TFunction } from 'i18next'
import { Link } from 'react-router-dom'
import { api } from '../apiClient'
import type { ContratColumnMetadata, ContratReferenceChoice, ContratReferenceChoices } from '../apiClient'
import { IconButton } from '../components/IconButton'
import { translateError } from '../errors'
import { cartoObjectPath } from '../cartographie/ObjectsTab'
import { cartoModelPath } from '../cartographie/ModelsTab'
import { definitionPath } from '../definitions/paths'
import type { SpecContext } from './filesSpec'

// Métadonnées des colonnes d'un contrat de fichiers (epic 5be349e8, ticket f48544d8). Gael,
// 15/12/2026 : « On choisit référence, puis comme c'est une référence on choisit le type
// d'objet, puis l'objet. Pour le type d'objet, n'oublie pas de mettre un filtre. » Le seul
// type est la référence ; les cibles viennent du serveur, limitées à ce que la personne lit.

export const METADATA_REFERENCE = 'reference'
const OBJECT = 'objet'
// Les genres de cible proposés avant les types de la cartographie, dans l'ordre de l'epic.
const KINDS = ['referentiel', 'definition', 'dataset', 'modele'] as const
// Une entrée « type de la cartographie » de la liste des types d'objet : chaque type est une
// entrée à part (décision de l'epic), toutes visant des objets.
const TYPE_PREFIX = `${OBJECT}:`

export function useReferenceChoices(spaceId: string, branchId: string) {
  return useQuery({
    queryKey: ['contrat-reference-choices', spaceId, branchId],
    queryFn: () => api.getContratReferenceChoices(spaceId, branchId),
  })
}

export function metadataOf(ctx: SpecContext, file: string, column: string): ContratColumnMetadata[] {
  return (ctx.spec.metadata ?? []).find((e) => e.file === file && e.column === column)?.items ?? []
}

/** La page de la cible, quand l'application en a une. */
export function targetPath(target: string, ref: string): string | null {
  switch (target) {
    case 'referentiel':
      return `/referentiels/${encodeURIComponent(ref)}`
    case 'definition':
      return definitionPath(ref)
    case OBJECT:
      return cartoObjectPath(ref)
    case 'dataset':
      return `/domaines/${encodeURIComponent(ref.split('/')[0] ?? ref)}`
    case 'modele':
      return cartoModelPath(ref)
    default:
      return null
  }
}

export function kindOptions(t: TFunction, choices: ContratReferenceChoices): { value: string; label: string }[] {
  const base = KINDS.filter((k) => choices.kinds.includes(k)).map((k) => ({ value: k, label: t(`contratFilesMetadataKind.${k}`) }))
  const types = choices.kinds.includes(OBJECT) ? choices.types.map((ty) => ({ value: `${TYPE_PREFIX}${ty.slug}`, label: ty.title })) : []
  return [...base, ...types]
}

function choicesOfKind(choices: ContratReferenceChoices, kind: string): ContratReferenceChoice[] {
  if (kind.startsWith(TYPE_PREFIX)) {
    const slug = kind.slice(TYPE_PREFIX.length)
    return choices.choices.filter((c) => c.kind === OBJECT && c.type === slug)
  }
  return choices.choices.filter((c) => c.kind === kind)
}

/** Le libellé de chaque cible ; la clé s'y ajoute quand deux cibles ont le même libellé. */
export function choiceLabels(list: ContratReferenceChoice[]): Map<string, string> {
  const counts = new Map<string, number>()
  for (const c of list) counts.set(c.label, (counts.get(c.label) ?? 0) + 1)
  return new Map(list.map((c) => [c.ref, (counts.get(c.label) ?? 0) > 1 && c.key ? `${c.label} (${c.key})` : c.label]))
}

function matches(text: string, needle: string): boolean {
  return text.toLowerCase().includes(needle.trim().toLowerCase())
}

/** Une référence : un lien vers la page de sa cible, avec son libellé quand il est connu.
 * « Introuvable » n'est dit que pour un genre que la personne lit, liste chargée : sans
 * elle, rien ne permet de distinguer une cible absente d'une cible cachée. */
export function ReferenceLink({ item, choices }: { item: ContratColumnMetadata; choices: ContratReferenceChoices | undefined }) {
  const { t } = useTranslation()
  if (item.type !== METADATA_REFERENCE) return <span className="muted">{t('contratFilesMetadataUnknownType', { type: item.type })}</span>
  const found = choices?.choices.find((c) => c.kind === item.target && c.ref === item.ref)
  const missing = choices !== undefined && choices.kinds.includes(item.target) && found === undefined
  const to = targetPath(item.target, item.ref)
  const text = found?.label ?? item.ref
  return (
    <span title={`${t(`contratFilesMetadataKind.${item.target}`, { defaultValue: item.target })} · ${item.ref}`}>
      {to && !missing ? <Link to={to}>{text}</Link> : <span className="mono">{text}</span>}
      {missing ? <span className="badge badge-warn">{t('contratFilesMetadataMissing')}</span> : null}
    </span>
  )
}

/** La section « Métadonnées » de la fenêtre d'une colonne : ce qui est posé, et l'ajout
 * (type de métadonnée, puis type d'objet, puis objet). Rien n'est écrit ici : la colonne
 * enregistrée emporte ses métadonnées. */
export function ColumnMetadataSection({
  ctx,
  items,
  onChange,
}: {
  ctx: SpecContext
  items: ContratColumnMetadata[]
  onChange: (next: ContratColumnMetadata[]) => void
}) {
  const { t } = useTranslation()
  const choices = useReferenceChoices(ctx.spaceId, ctx.branchId)
  const [adding, setAdding] = useState(false)
  const problem = ctx.spec.metadata_problem
  return (
    <fieldset className="contrat-files-fieldset stack stack-tight">
      <legend className="field-label">{t('contratFilesMetadata')}</legend>
      {problem ? (
        <p className="carto-model-warn" role="status">
          {translateError(t, { error: problem.code, error_args: { detail: problem.detail } })}
        </p>
      ) : null}
      {items.length === 0 ? <p className="muted">{t('contratFilesMetadataNone')}</p> : null}
      {items.length > 0 ? (
        <ul className="list-plain stack stack-tight" aria-label={t('contratFilesMetadata')}>
          {items.map((item, index) => (
            <li key={`${item.type}-${item.target}-${item.ref}`} className="row">
              <span className="muted">{t(`contratFilesMetadataType.${item.type}`, { defaultValue: item.type })}</span>
              <ReferenceLink item={item} choices={choices.data} />
              {ctx.writable ? (
                <IconButton
                  icon="remove"
                  label={t('contratFilesMetadataRemove', { name: item.ref })}
                  onClick={() => onChange(items.filter((_, i) => i !== index))}
                />
              ) : null}
            </li>
          ))}
        </ul>
      ) : null}
      {ctx.writable && !problem && !adding ? (
        <div className="row">
          <button type="button" className="btn btn-sm" onClick={() => setAdding(true)}>
            {t('contratFilesMetadataAdd')}
          </button>
        </div>
      ) : null}
      {adding && choices.data ? (
        <ReferencePicker
          choices={choices.data}
          taken={items}
          onAdd={(item) => {
            onChange([...items, item])
            setAdding(false)
          }}
          onCancel={() => setAdding(false)}
        />
      ) : null}
    </fieldset>
  )
}

function ReferencePicker({
  choices,
  taken,
  onAdd,
  onCancel,
}: {
  choices: ContratReferenceChoices
  taken: ContratColumnMetadata[]
  onAdd: (item: ContratColumnMetadata) => void
  onCancel: () => void
}) {
  const { t } = useTranslation()
  const [kindFilter, setKindFilter] = useState('')
  const [chosenKind, setKind] = useState('')
  const [targetFilter, setTargetFilter] = useState('')
  const [chosenRef, setRef] = useState('')
  const kinds = useMemo(() => kindOptions(t, choices).filter((k) => matches(k.label, kindFilter)), [t, choices, kindFilter])
  // Un choix que le filtre a fait sortir de la liste n'est plus choisi : la liste affichée
  // dit toujours ce qui sera ajouté.
  const kind = kinds.some((k) => k.value === chosenKind) ? chosenKind : ''
  const ofKind = useMemo(() => (kind ? choicesOfKind(choices, kind) : []), [choices, kind])
  const labels = useMemo(() => choiceLabels(ofKind), [ofKind])
  const targets = ofKind.filter(
    (c) =>
      !taken.some((m) => m.target === c.kind && m.ref === c.ref) &&
      (matches(labels.get(c.ref) ?? c.label, targetFilter) || matches(c.key, targetFilter)),
  )
  const ref = targets.some((c) => c.ref === chosenRef) ? chosenRef : ''
  const target = kind.startsWith(TYPE_PREFIX) ? OBJECT : kind
  return (
    <div className="stack stack-tight">
      <label className="field">
        <span className="field-label">{t('contratFilesMetadataTypeLabel')}</span>
        <select className="input" value={METADATA_REFERENCE} disabled>
          <option value={METADATA_REFERENCE}>{t(`contratFilesMetadataType.${METADATA_REFERENCE}`)}</option>
        </select>
      </label>
      <div className="field">
        <span className="field-label">{t('contratFilesMetadataKindLabel')}</span>
        <input
          className="input"
          type="search"
          aria-label={t('contratFilesMetadataKindFilter')}
          placeholder={t('contratFilesMetadataKindFilter')}
          value={kindFilter}
          onChange={(e) => setKindFilter(e.target.value)}
        />
        <select className="input" aria-label={t('contratFilesMetadataKindLabel')} value={kind} onChange={(e) => setKind(e.target.value)}>
          <option value="">{t('contratFilesMetadataKindNone')}</option>
          {kinds.map((k) => (
            <option key={k.value} value={k.value}>
              {k.label}
            </option>
          ))}
        </select>
      </div>
      {kind ? (
        <div className="field">
          <span className="field-label">{t('contratFilesMetadataTargetLabel')}</span>
          <input
            className="input"
            type="search"
            aria-label={t('contratFilesMetadataTargetFilter')}
            placeholder={t('contratFilesMetadataTargetFilter')}
            value={targetFilter}
            onChange={(e) => setTargetFilter(e.target.value)}
          />
          <select className="input" aria-label={t('contratFilesMetadataTargetLabel')} value={ref} onChange={(e) => setRef(e.target.value)}>
            <option value="">{targets.length > 0 ? t('contratFilesMetadataTargetNone') : t('contratFilesMetadataTargetEmpty')}</option>
            {targets.map((c) => (
              <option key={c.ref} value={c.ref}>
                {labels.get(c.ref) ?? c.label}
              </option>
            ))}
          </select>
        </div>
      ) : null}
      <div className="row">
        <button type="button" className="btn btn-sm" disabled={!ref} onClick={() => onAdd({ type: METADATA_REFERENCE, target, ref })}>
          {t('contratFilesMetadataAddConfirm')}
        </button>
        <button type="button" className="btn btn-sm" onClick={onCancel}>
          {t('cancelEdit')}
        </button>
      </div>
    </div>
  )
}
