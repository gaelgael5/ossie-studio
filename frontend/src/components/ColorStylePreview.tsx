import type { CSSProperties } from 'react'
import { useTranslation } from 'react-i18next'
import { styleTokens, type StyleColors } from '../colorStyle'

/** Un morceau d'écran aux couleurs d'un style : la barre avec son entrée ouverte et un
 * cartouche, puis un bouton, un lien et une pastille. Un dessin, pas des commandes : masqué
 * aux lecteurs d'écran, le nom du style est écrit à côté. */
export function ColorStylePreview({ colors }: { colors: StyleColors }) {
  const { t } = useTranslation()
  return (
    <div className="color-style-preview" style={styleTokens(colors) as CSSProperties} aria-hidden="true">
      <div className="color-style-preview-bar">
        <svg className="brand-mark" viewBox="0 0 26 18" focusable="false">
          <path d="M3 14h8l6-10h6" />
          <circle cx="3" cy="14" r="2.4" />
          <circle cx="11" cy="14" r="2.4" />
          <circle className="brand-mark-end" cx="23" cy="4" r="2.4" />
        </svg>
        <span className="color-style-preview-active">{t('colorStyleSampleOpened')}</span>
        <span className="color-style-preview-entry">{t('colorStyleSampleEntry')}</span>
        <span className="color-style-preview-chip">{t('navSpaceLabel')}</span>
      </div>
      <div className="color-style-preview-page">
        <span className="color-style-preview-button">{t('colorStyleSampleButton')}</span>
        <span className="color-style-preview-link">{t('colorStyleSampleLink')}</span>
        <span className="chip">{t('colorStyleSampleTag')}</span>
      </div>
    </div>
  )
}
