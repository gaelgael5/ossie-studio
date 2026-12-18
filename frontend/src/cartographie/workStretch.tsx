import { useEffect, useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Icon, IconButton } from '../components/IconButton'
import { modText, useEscape, withShortcut } from '../components/shortcuts'

// Le plein écran de travail et les boutons en icônes communs aux pages de dessin de la
// cartographie : modèle (ticket fe227f74), puis séquence, processus et décision (Gael,
// 18/12/2026 : « les boutons ne sont pas harmonisés avec ceux des modèles […] avoir la
// possibilité de pouvoir avoir le full screen »). Un seul endroit, pour que les quatre pages
// se comportent de la même façon.

/** La classe de la page en plein écran de travail (CSS : `.carto-model-page-stretched`). */
export const STRETCHED_CLASS = 'carto-model-page-stretched'

/**
 * Le plein écran de travail. Mise en page CSS (élément fixé sur toute la fenêtre) plutôt que
 * l'API Fullscreen du navigateur, ticket fe227f74 piège 9 : l'API cache tout ce qui n'est pas
 * rendu dans l'élément (infobulles, fenêtres « Propriétés », « Exporter »…), sort sur Échap
 * sans que la page ait la main, et exige un geste de la personne (un raccourci clavier n'en
 * est pas toujours un). Le défilement de la page derrière est bloqué (piège 11). `onResize`
 * recalcule le dessin à l'entrée et à la sortie (piège 10 : diagram-js ne voit pas seul que son
 * conteneur change de taille), en deux passages, le second quand la mise en page a fini de
 * bouger. Échap en sort ; quitter la page aussi.
 */
export function useWorkStretch(onResize?: () => void) {
  const [stretched, setStretched] = useState(false)
  const resize = useRef(onResize)
  resize.current = onResize
  useEffect(() => {
    document.documentElement.classList.toggle('work-stretched', stretched)
    const run = () => {
      try {
        resize.current?.()
      } catch {
        // Dessin pas encore monté ou déjà retiré : rien à recalculer.
      }
    }
    const first = requestAnimationFrame(run)
    const second = window.setTimeout(run, 150)
    return () => {
      cancelAnimationFrame(first)
      window.clearTimeout(second)
    }
  }, [stretched])
  // La page quittée dans ce mode : le défilement de la page suivante est rendu.
  useEffect(() => () => document.documentElement.classList.remove('work-stretched'), [])
  useEscape(stretched, () => setStretched(false))
  return { stretched, setStretched, toggle: () => setStretched((on) => !on) }
}

/** Le bouton du plein écran de travail, avec son raccourci dans l'infobulle. */
export function StretchButton({ stretched, onToggle, shortcut }: { stretched: boolean; onToggle: () => void; shortcut: string }) {
  const { t } = useTranslation()
  const label = stretched ? t('cartoModelStretchOff') : t('cartoModelStretch')
  return (
    <IconButton
      icon={stretched ? 'collapse' : 'expand'}
      label={label}
      tooltip={withShortcut(label, shortcut)}
      aria-pressed={stretched}
      onClick={onToggle}
    />
  )
}

/** « Enregistrer » en icône (Ctrl/⌘ + S), une roue pendant l'enregistrement. */
export function SaveIconButton({ busy, disabled, onClick }: { busy: boolean; disabled: boolean; onClick: () => void }) {
  const { t } = useTranslation()
  return (
    <button
      type="button"
      className="btn btn-primary btn-sm btn-icon"
      aria-label={t('cartoModelSave')}
      title={withShortcut(t('cartoModelSave'), modText('S'))}
      aria-busy={busy}
      disabled={disabled || busy}
      onClick={onClick}
    >
      {busy ? <span className="spinner spinner-sm" role="status" aria-label={t('cartoModelSaveBusy')} /> : <Icon name="save" />}
    </button>
  )
}
