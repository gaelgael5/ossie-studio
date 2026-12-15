import { useTranslation } from 'react-i18next'
import type { CartoRelationStyle, CartoRelationStylePattern } from '../apiClient'

// Zone « Style du trait » de la fiche d’un type de relation (ticket 19e6b7fe, epic « Style des
// relations par type »). Gael, 15/12/2026 : « je voudrais avoir le choix de la mise en forme »
// des relations d’un type, au lieu du trait imposé par la notation. Le réglage est la clé
// `x-style` du schéma du type : il s’enregistre avec le reste du type (un seul « Enregistrer »,
// un seul commit), jamais dans un fichier de réglages à part. Ses valeurs sont exactement
// celles du `RelationStyle` d’urban-archimate : les dessins les transmettent sans traduction.

/** La clé du schéma du type qui porte le réglage. */
export const STYLE_KEY = 'x-style'
export const STYLE_PATTERNS: CartoRelationStylePattern[] = ['plein', 'tirets', 'pointilles']
const WIDTHS = [1, 2, 3, 4, 5, 6]
const COLOR = /^#[0-9a-fA-F]{6}$/
// La couleur proposée quand on passe à « Couleur choisie » : le sélecteur en exige une.
const DEFAULT_COLOR = '#c0392b'

/**
 * Les seuls champs valides d’un `x-style` (même règle que le serveur, `relation_style`) : une
 * valeur écrite à la main qui ne va pas est ignorée champ par champ, le serveur la signale.
 */
export function validStyle(value: unknown): CartoRelationStyle {
  if (value === null || typeof value !== 'object' || Array.isArray(value)) return {}
  const raw = value as Record<string, unknown>
  const style: CartoRelationStyle = {}
  if (STYLE_PATTERNS.includes(raw.motif as CartoRelationStylePattern)) style.motif = raw.motif as CartoRelationStylePattern
  if (typeof raw.couleur === 'string' && COLOR.test(raw.couleur)) style.couleur = raw.couleur
  if (typeof raw.epaisseur === 'number' && raw.epaisseur >= 1 && raw.epaisseur <= 6) style.epaisseur = raw.epaisseur
  return style
}

/** Le motif de l’aperçu, en `stroke-dasharray` ; la notation est montrée en trait plein. */
const DASHES: Record<CartoRelationStylePattern, string | undefined> = {
  plein: undefined,
  tirets: '8 5',
  pointilles: '2 4',
}

interface Props {
  id: string
  value: CartoRelationStyle
  /** Le style réglé ; un objet vide revient à la notation (la clé est retirée). */
  onChange: (style: CartoRelationStyle) => void
  readOnly?: boolean
}

export function RelationStyleField({ id, value, onChange, readOnly = false }: Props) {
  const { t } = useTranslation()
  const set = (patch: Partial<CartoRelationStyle>) => {
    const next: CartoRelationStyle = { ...value, ...patch }
    // L’ordre des clés est celui du ticket (motif, couleur, épaisseur) : le fichier écrit
    // reste stable d’un enregistrement à l’autre.
    const ordered: CartoRelationStyle = {}
    if (next.motif) ordered.motif = next.motif
    if (next.couleur) ordered.couleur = next.couleur
    if (next.epaisseur) ordered.epaisseur = next.epaisseur
    onChange(ordered)
  }
  const colorChosen = value.couleur !== undefined
  return (
    <section className="panel stack carto-relation-style" aria-label={t('cartoRelationStyle')}>
      <h3 className="field-label">{t('cartoRelationStyle')}</h3>
      <p className="muted small">{t('cartoRelationStyleHint')}</p>
      <div className="row carto-relation-style-fields">
        <div className="field">
          <label className="field-label" htmlFor={`${id}-motif`}>
            {t('cartoRelationStylePattern')}
          </label>
          <select
            id={`${id}-motif`}
            className="input"
            value={value.motif ?? ''}
            disabled={readOnly}
            onChange={(e) => set({ motif: (e.target.value || undefined) as CartoRelationStylePattern | undefined })}
          >
            <option value="">{t('cartoRelationStylePattern_notation')}</option>
            {STYLE_PATTERNS.map((p) => (
              <option key={p} value={p}>
                {t(`cartoRelationStylePattern_${p}`)}
              </option>
            ))}
          </select>
        </div>
        <div className="field">
          <span className="field-label">{t('cartoRelationStyleColor')}</span>
          <label className="row">
            <input
              type="checkbox"
              checked={colorChosen}
              disabled={readOnly}
              onChange={(e) => set({ couleur: e.target.checked ? DEFAULT_COLOR : undefined })}
            />
            {colorChosen ? t('cartoRelationStyleColorChosen') : t('cartoRelationStyleColorNotation')}
          </label>
          {colorChosen ? (
            <input
              id={`${id}-couleur`}
              type="color"
              aria-label={t('cartoRelationStyleColorChosen')}
              value={value.couleur}
              disabled={readOnly}
              onChange={(e) => set({ couleur: e.target.value })}
            />
          ) : null}
        </div>
        <div className="field">
          <label className="field-label" htmlFor={`${id}-epaisseur`}>
            {t('cartoRelationStyleWidth')}
          </label>
          <select
            id={`${id}-epaisseur`}
            className="input"
            value={value.epaisseur ?? ''}
            disabled={readOnly}
            onChange={(e) => set({ epaisseur: e.target.value ? Number(e.target.value) : undefined })}
          >
            <option value="">{t('cartoRelationStyleWidthNotation')}</option>
            {WIDTHS.map((w) => (
              <option key={w} value={w}>
                {t('cartoRelationStyleWidthPx', { count: w })}
              </option>
            ))}
          </select>
        </div>
      </div>
      <svg
        className="carto-relation-style-preview"
        role="img"
        aria-label={t('cartoRelationStylePreview')}
        viewBox="0 0 200 20"
        width="200"
        height="20"
      >
        <line
          data-testid="carto-relation-style-line"
          x1="4"
          y1="10"
          x2="196"
          y2="10"
          stroke={value.couleur ?? 'currentColor'}
          strokeWidth={value.epaisseur ?? 1.5}
          strokeDasharray={value.motif ? DASHES[value.motif] : undefined}
        />
      </svg>
    </section>
  )
}
