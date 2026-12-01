import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import type { CartoDmnTool, CartoDmnToolGroup } from '../apiClient'
import { ArchimateIcon } from './ArchimateIcon'

// La boîte à outils d'une décision (ticket 370d1409) : le composant urban-dmn n'en a pas,
// Ossie l'affiche à côté de l'éditeur (Gael, 30/11 : un clic pose l'objet, sans
// glisser-déposer). « Liés à la décision » d'abord — ce que l'objet détaillé accède,
// ce qui lui est relié par une influence ou une association —, puis les autres objets de
// l'espace des mêmes types. Chaque outil dit ce qu'il devient : donnée d'entrée ou
// source de connaissance.

const GROUP_LABELS: Record<CartoDmnToolGroup['id'], string> = {
  lies: 'cartoDmnToolsLinked',
  autres: 'cartoDmnToolsOthers',
  objets: 'cartoDmnToolsSpace',
}

interface Props {
  groups: CartoDmnToolGroup[]
  disabled?: boolean
  onPick: (tool: CartoDmnTool) => void
}

export function DecisionToolbox({ groups, disabled = false, onPick }: Props) {
  const { t } = useTranslation()
  const [search, setSearch] = useState('')
  const needle = search.trim().toLocaleLowerCase()
  const shown = groups
    .map((g) => ({
      ...g,
      outils: g.outils.filter(
        (tool) => !needle || `${tool.nom} ${tool.description}`.toLocaleLowerCase().includes(needle),
      ),
    }))
    .filter((g) => g.outils.length > 0)
  return (
    <aside className="panel carto-dmn-toolbox" aria-label={t('cartoDmnToolbox')}>
      <h2 className="carto-detail-title">{t('cartoDmnToolbox')}</h2>
      <p className="muted small">{t('cartoDmnToolboxHint')}</p>
      <input
        className="input"
        type="search"
        aria-label={t('cartoDmnToolboxSearch')}
        placeholder={t('cartoDmnToolboxSearch')}
        value={search}
        onChange={(e) => setSearch(e.target.value)}
      />
      {shown.length === 0 ? <p className="muted small">{t('cartoDmnToolboxEmpty')}</p> : null}
      {shown.map((group) => (
        <section key={group.id} className="carto-dmn-tool-group" aria-label={t(GROUP_LABELS[group.id])}>
          <h3 className="carto-dmn-tool-group-title">{t(GROUP_LABELS[group.id])}</h3>
          <ul className="carto-dmn-tools">
            {group.outils.map((tool) => (
              <li key={tool.ref}>
                <button
                  type="button"
                  className="carto-dmn-tool"
                  disabled={disabled}
                  aria-label={t('cartoDmnPlace', { name: tool.nom, element: t(`cartoDmnElement_${tool.element}`) })}
                  onClick={() => onPick(tool)}
                >
                  <ArchimateIcon svg={tool.icone} />
                  <span className="carto-dmn-tool-text">
                    <span className="carto-dmn-tool-name">{tool.nom}</span>
                    <span className="muted small">{tool.description}</span>
                    <span className="carto-dmn-tool-element">{t(`cartoDmnElement_${tool.element}`)}</span>
                  </span>
                </button>
              </li>
            ))}
          </ul>
        </section>
      ))}
    </aside>
  )
}
