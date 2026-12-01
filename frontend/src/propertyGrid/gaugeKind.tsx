import { GaugeEdit, GaugeView, gaugeOf } from './gauge'
import type { KindEditProps, KindProps, ValueKind } from './valueKinds'

// La jauge à traits dans le registre des rendus (ticket 3d47f578, epic « Property grid -
// Jauge à traits ») : une propriété entière réglée en jauge (contrôle `jauge` du fichier
// d'extension, échelle = `minimum` / `maximum` du schéma) s'affiche en traits dans toutes
// les property grids (fiche d'un objet, inspecteur du diagramme, panneau de valeur d'un
// référentiel) et en traits réduits dans les listes (table des valeurs d'un référentiel).
// Une échelle mal réglée : le genre ne s'applique pas, le contrôle déduit reprend.

function Grid({ schema, value, settings }: KindProps) {
  const scale = gaugeOf(schema, settings)
  return scale ? <GaugeView scale={scale} value={value} /> : <span>{String(value ?? '')}</span>
}

function Compact({ schema, value, settings }: KindProps) {
  const scale = gaugeOf(schema, settings)
  return scale ? <GaugeView scale={scale} value={value} compact /> : <>{String(value ?? '')}</>
}

function Edit({ schema, value, settings, label, required, onChange }: KindEditProps) {
  const scale = gaugeOf(schema, settings)
  if (!scale) return null
  return <GaugeEdit scale={scale} value={value} label={label} clearable={!required} autoFocus onChange={onChange} />
}

export const GAUGE_KIND: ValueKind = {
  Grid,
  Compact,
  Edit,
  accepts: (schema, settings) => gaugeOf(schema, settings) !== null,
  showsEmpty: true,
}
