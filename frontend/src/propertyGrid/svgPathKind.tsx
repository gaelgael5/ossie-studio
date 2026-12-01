import { useTranslation } from 'react-i18next'
import type { KindEditProps, KindProps, ValueKind } from './valueKinds'

// Le genre « tracé SVG » (ticket 95fec2d9, epic « Property grid - Socle ») : une propriété
// texte de `format: svg-path` porte le tracé d'une icône (Gael : « la propriété svg est en
// réalité une icône vectorielle »). Liste : l'icône 20×20, le tracé en infobulle ; grille :
// l'icône 24×24 puis le tracé en police à chasse fixe, tronqué ; édition : le tracé, avec
// l'aperçu de l'icône à côté, mis à jour à la frappe.
//
// Sécurité : jamais de SVG brut ; seul l'attribut `d` sert, dans un <path> construit ici.
// Les icônes du référentiel « Icônes » sont pleines (Gael, 30/11), remplies de la couleur
// du texte en règle evenodd, comme leur affichage dans la cartographie (`ValueIcon`).
// Un tracé invalide : une icône vide et une marque d'avertissement, sans erreur.

/** Un tracé lisible : commence par un déplacement, ne contient que des commandes de tracé
 * et des nombres, et reste d'une taille raisonnable. */
export function isSvgPath(value: unknown): value is string {
  if (typeof value !== 'string') return false
  const d = value.trim()
  return d.length > 0 && d.length <= 10000 && /^[Mm][\sMmLlHhVvCcSsQqTtAaZz0-9.,eE+-]*$/.test(d) && /\d/.test(d)
}

export function SvgPathIcon({ value, size }: { value: unknown; size: number }) {
  const { t } = useTranslation()
  const valid = isSvgPath(value)
  return (
    <span className={`pv-svg-icon${valid ? '' : ' pv-svg-invalid'}`} style={{ width: size, height: size }}>
      <svg viewBox="0 0 24 24" width={size} height={size} fill="currentColor" fillRule="evenodd" aria-hidden="true">
        {valid ? <path d={value} /> : null}
      </svg>
      {valid ? null : (
        <span className="pv-svg-warning" role="img" aria-label={t('pvSvgInvalid')} title={t('pvSvgInvalid')}>
          !
        </span>
      )}
    </span>
  )
}

function Compact({ value }: KindProps) {
  const text = typeof value === 'string' ? value : ''
  if (!text) return null
  return (
    <span className="pv-svg" title={text}>
      <SvgPathIcon value={text} size={20} />
    </span>
  )
}

function Grid({ value }: KindProps) {
  const text = typeof value === 'string' ? value : String(value)
  return (
    <span className="pv-svg-grid">
      <SvgPathIcon value={text} size={24} />
      <span className="mono pv-svg-path" title={text}>
        {text}
      </span>
    </span>
  )
}

function Edit({ value, label, onChange }: KindEditProps) {
  const text = typeof value === 'string' ? value : ''
  return (
    <span className="row pv-svg-edit">
      <input
        className="input mono"
        aria-label={label}
        value={text}
        autoFocus
        spellCheck={false}
        onChange={(e) => onChange(e.target.value === '' ? undefined : e.target.value)}
      />
      <SvgPathIcon value={text} size={24} />
    </span>
  )
}

export const SVG_PATH_KIND: ValueKind = { Grid, Compact, Edit }
