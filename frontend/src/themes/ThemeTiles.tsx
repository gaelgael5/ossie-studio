import type { ReactNode } from 'react'
import { useQuery } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { api } from '../apiClient'
import type { ThemeLocalDocument } from '../apiClient'
import { DecisionPreview } from '../cartographie/DecisionPreview'
import { ModelPreview } from '../cartographie/ModelPreview'
import { ProcessPreview } from '../cartographie/ProcessPreview'
import { ThemeLocalIcon } from '../documentation/NatureIcon'
import { ElementIcon } from './ElementIcon'
import { ElementLink } from './ElementLink'
import type { ThemeGroup, ThemeRow } from './groups'

// Les éléments d'un thème en vignettes (Gael, 04/12/2026 : « j'aimerais bien avoir les
// vignettes »), comme dans les listes de la Cartographie : un modèle, un processus ou une
// décision montre son aperçu ; les autres éléments leur icône. Les aperçus viennent des
// listes de la Cartographie (mêmes clés de cache que ses onglets), lues seulement si le
// thème contient ce type d'élément.

/** Les aperçus disponibles, par type d'élément du thème puis par identité. */
export type ThemePreviews = Record<string, Map<string, ReactNode>>

export function useThemePreviews(spaceId: string, branchId: string, groups: ThemeGroup[], enabled: boolean): ThemePreviews {
  const has = (type: string) => enabled && groups.some((g) => g.type === type && g.rows.length > 0)
  const models = useQuery({
    queryKey: ['carto-models', spaceId, branchId],
    queryFn: () => api.listCartoModels(spaceId, branchId),
    enabled: has('carto_modele'),
  })
  const processes = useQuery({
    queryKey: ['carto-processes', spaceId, branchId],
    queryFn: () => api.listCartoProcesses(spaceId, branchId),
    enabled: has('processus'),
  })
  const decisions = useQuery({
    queryKey: ['carto-decisions', spaceId, branchId],
    queryFn: () => api.listCartoDecisions(spaceId, branchId),
    enabled: has('decision'),
  })
  return {
    carto_modele: new Map((models.data?.models ?? []).map((m) => [m.slug, <ModelPreview key={m.slug} preview={m.preview} />])),
    processus: new Map((processes.data?.processes ?? []).map((p) => [p.key, <ProcessPreview key={p.key} preview={p.preview} />])),
    decision: new Map((decisions.data?.decisions ?? []).map((d) => [d.key, <DecisionPreview key={d.key} preview={d.preview} />])),
  }
}

export function ThemeTiles({
  group,
  previews,
  editable,
  openDocument,
  onOpenDocument,
  onRemove,
  id,
  label,
  stateBadges,
}: {
  group: ThemeGroup
  previews: ThemePreviews
  editable: boolean
  openDocument: string
  onOpenDocument: (document: ThemeLocalDocument) => void
  onRemove: (row: ThemeRow) => void
  id: string
  label: string
  /** Les badges d'état d'un document local (ceux de la page du thème). */
  stateBadges: (state: ThemeLocalDocument['state']) => ReactNode
}) {
  const { t } = useTranslation()
  return (
    <ul id={id} className="carto-grid theme-tiles" aria-label={label}>
      {group.rows.map((row) => (
        <li key={row.key} className={`carto-card theme-tile${row.kind === 'local' && row.document.slug === openDocument ? ' active' : ''}`}>
          <div className="theme-tile-thumb">
            {row.kind === 'element' ? (
              (previews[row.element.type]?.get(row.element.id) ?? (
                <ElementIcon element={row.element} decorative={row.element.exists !== true} />
              ))
            ) : (
              <ThemeLocalIcon />
            )}
          </div>
          <div className="theme-tile-body">
            {row.kind === 'element' ? (
              row.element.exists === true ? (
                <ElementLink reference={row.element} className="carto-card-title theme-tile-title">
                  {row.title}
                </ElementLink>
              ) : (
                <span className="mono theme-tile-title theme-row-unlinked">
                  {row.element.id}{' '}
                  <span className={`badge ${row.element.exists === false ? 'badge-danger' : 'badge-muted'}`}>
                    {t(row.element.exists === false ? 'themeBroken' : 'themeHidden')}
                  </span>
                </span>
              )
            ) : (
              <button
                type="button"
                className="btn-link carto-card-title theme-tile-title"
                aria-current={row.document.slug === openDocument ? 'true' : undefined}
                onClick={() => onOpenDocument(row.document)}
              >
                {row.title}
              </button>
            )}
            {row.kind === 'element' && row.element.object_type_title ? (
              <span className="muted small">{row.element.object_type_title}</span>
            ) : null}
            {/* L'identité, sauf pour une référence cassée ou cachée : elle en tient déjà lieu de titre. */}
            {row.kind === 'local' || row.element.exists === true ? (
              <span className="mono muted small">{row.kind === 'element' ? row.element.id : row.document.slug}</span>
            ) : null}
            {row.kind === 'local' ? stateBadges(row.document.state) : null}
          </div>
          {editable ? (
            <div className="carto-card-foot">
              <button
                type="button"
                className="btn btn-sm theme-row-remove"
                aria-label={t('themeRemoveLabel', { title: row.title })}
                onClick={() => onRemove(row)}
              >
                {t('themeRemove')}
              </button>
            </div>
          ) : null}
        </li>
      ))}
    </ul>
  )
}
