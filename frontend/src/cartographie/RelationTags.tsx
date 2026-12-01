import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import type { CartoTreeTag } from '../apiClient'
import type { RelatedItem } from './RelationChevrons'

// Les étiquettes d'un nœud (arbre, ticket 1fb8fac3 ; carte de capacités, ticket 92014f4f) :
// les objets reliés par une deuxième puis une troisième relation, par nom. Les deux
// familles se distinguent par leur style (pastilles pleines, puis en pointillés) et par
// le titre de leur relation, en infobulle et dans le nom accessible. Au-delà de 4 par
// relation, « +N » déplie le reste. Un clic montre la documentation de l'objet.

/** Étiquettes montrées d'une relation sur un nœud avant « +N ». */
const TAGS_SHOWN = 4

export function tagItem(tag: CartoTreeTag): RelatedItem {
  return { name: tag.name, key: tag.key, ref: tag.ref, exists: true, documentation: tag.documentation }
}

export function RelationTags({
  idPrefix,
  groups,
  titles,
  pickedId,
  onPick,
}: {
  /** Préfixe unique du nœud : identifie chaque étiquette choisie. */
  idPrefix: string
  groups: CartoTreeTag[][]
  /** Le titre de chaque relation d'étiquettes, dans l'ordre du réglage. */
  titles: string[]
  pickedId: string | null
  onPick: (id: string, item: RelatedItem) => void
}) {
  const { t } = useTranslation()
  const [open, setOpen] = useState<Set<number>>(() => new Set())
  if (!groups.some((g) => g.length > 0)) return null
  return (
    <span className="row carto-tree-tags">
      {groups.map((group, g) => {
        const relation = titles[g] ?? ''
        const shown = open.has(g) ? group : group.slice(0, TAGS_SHOWN)
        const more = group.length - shown.length
        return (
          <span key={g} className={`row carto-tree-tag-group carto-tree-tag-${g + 1}`}>
            {shown.map((tag) => {
              const id = `tag:${idPrefix}:${g}:${tag.ref}`
              return (
                <button
                  key={tag.ref}
                  type="button"
                  className={`carto-tree-tag${pickedId === id ? ' active' : ''}`}
                  title={relation}
                  aria-label={t('cartoTreeTag', { relation, name: tag.name })}
                  aria-pressed={pickedId === id}
                  onClick={(e) => {
                    e.stopPropagation()
                    onPick(id, tagItem(tag))
                  }}
                >
                  {tag.name}
                </button>
              )
            })}
            {more > 0 ? (
              <button
                type="button"
                className="carto-tree-tag carto-tree-tag-more"
                aria-label={t('cartoTreeTagsMoreOf', { count: more, relation })}
                onClick={(e) => {
                  e.stopPropagation()
                  setOpen((current) => new Set(current).add(g))
                }}
              >
                {t('cartoTreeTagsMore', { count: more })}
              </button>
            ) : null}
          </span>
        )
      })}
    </span>
  )
}
