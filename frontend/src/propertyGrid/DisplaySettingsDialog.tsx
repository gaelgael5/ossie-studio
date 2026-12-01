import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { errorMessages } from '../errors'
import { BusyButton } from '../components/BusyButton'
import { ErrorList } from '../components/ErrorList'
import { ValueIcon } from '../components/ValueIcon'
import { Dialog } from '../cartographie/DialogParts'
import { IconButton } from '../components/IconButton'
import { type DisplayIcon, type DisplayRule, type DisplaySettings, DisplayIcons, DisplayValue, RENDERINGS, type Rendering, renderingOf } from './display'
import type { Schema } from './controls'

// La fenêtre « Personnaliser l'affichage » (ticket 65cacaec, ouverte à toute propriété à
// valeurs connues par le ticket 1341837e) : une ligne par valeur, avec son icône (prise
// dans le référentiel `icones` de l'espace, dessinée dans la liste) et sa couleur, et un
// aperçu. Le réglage s'applique aux réglages de la propriété en mémoire et s'enregistre
// avec le schéma (type de la cartographie ou modèle d'un référentiel) : un seul
// « Enregistrer », un seul commit.

const DEFAULT_COLOR = '#2563eb'

export interface DisplayIconEntry {
  code: string
  label: string
  svg: string
}

/** Ce qu'il faut à la fenêtre, fourni par l'écran : les icônes (null : le référentiel
 *  manque ; undefined : en cours de lecture), de quoi les créer, et les valeurs d'une
 *  propriété liée à un référentiel (types de la cartographie). */
export interface DisplaySource {
  icons: DisplayIconEntry[] | null | undefined
  error?: unknown
  canCreateIcons: boolean
  onCreateIcons?: () => void
  creatingIcons?: boolean
  createError?: unknown
  linked?: { referentiel: string; values: { value: string; hint: string }[] }
}


/** Le choix d'une icône, les icônes dessinées (Gael, 30/11 : « Il faut les icones dans
 *  le menu sinon compliqué ») : une liste native ne sait montrer que du texte. La grille
 *  s'ouvre dans la cellule, sous le bouton, plutôt qu'en surimpression : le tableau de la
 *  fenêtre défile et rognerait un menu flottant. */
export function IconPicker({
  label,
  value,
  icons,
  color,
  disabled,
  onChange,
}: {
  label: string
  value: string
  icons: { code: string; label: string; svg: string }[]
  color: string
  disabled: boolean
  onChange: (code: string) => void
}) {
  const { t } = useTranslation()
  const [open, setOpen] = useState(false)
  const current = icons.find((i) => i.code === value)
  const pick = (code: string) => {
    onChange(code)
    setOpen(false)
  }
  return (
    <div className="carto-icon-picker">
      <button
        type="button"
        className="select carto-icon-picker-button"
        aria-label={label}
        aria-haspopup="listbox"
        aria-expanded={open}
        disabled={disabled}
        onClick={() => setOpen((o) => !o)}
      >
        {current ? (
          <span className="carto-value-shown">
            <ValueIcon svg={current.svg} color={color} label={current.label} />
            {current.label}
          </span>
        ) : value ? (
          t('cartoDisplayIconGone', { icon: value })
        ) : (
          t('cartoDisplayNoIcon')
        )}
      </button>
      {open && !disabled ? (
        <div
          role="listbox"
          aria-label={label}
          className="carto-icon-picker-menu"
          onKeyDown={(e) => {
            if (e.key === 'Escape') setOpen(false)
          }}
        >
          <button type="button" role="option" aria-selected={!value} className="carto-icon-picker-none" onClick={() => pick('')}>
            {t('cartoDisplayNoIcon')}
          </button>
          {icons.map((i) => (
            <button
              key={i.code}
              type="button"
              role="option"
              aria-selected={i.code === value}
              aria-label={i.label}
              title={i.label}
              className="carto-icon-picker-option"
              onClick={() => pick(i.code)}
            >
              <ValueIcon svg={i.svg} color={color} label={i.label} size={20} />
            </button>
          ))}
        </div>
      ) : null}
    </div>
  )
}


// Une ligne : icône (vide : aucune), couleur ; pour un booléen (ticket 586cb202), le
// libellé affiché et « Ne rien afficher ».
type Row = { icon: string; color: string; label?: string; hidden?: boolean }

export function DisplaySettingsDialog({
  title,
  hint,
  values,
  display,
  source,
  schema,
  readOnly,
  onApply,
  onClose,
}: {
  title: string
  hint: string
  /** Le schéma de la propriété (libellés et liste de l'aperçu). */
  schema?: Schema
  /** Les valeurs réglables, dans l'ordre (énumération ou valeurs du référentiel). */
  values: { value: string; hint: string }[]
  display: DisplaySettings | undefined
  source: DisplaySource
  readOnly: boolean
  /** L'affichage réglé (undefined : plus aucun), appliqué aux réglages en mémoire. */
  onApply: (next: DisplaySettings | undefined) => void
  onClose: () => void
}) {
  const { t } = useTranslation()
  const saved = display?.valeurs ?? {}
  // Ticket 586cb202 : un booléen se règle en badge par défaut, avec un libellé par valeur.
  const boolean = schema?.type === 'boolean'
  // Ticket 6baab99c : le rendu de la propriété ; en badge, l'icône d'une valeur est facultative.
  const [rendering, setRendering] = useState<Rendering>(boolean && !display?.rendu ? 'badge' : renderingOf(display))
  const [rows, setRows] = useState<Record<string, Row | null>>(() =>
    Object.fromEntries(
      Object.entries(saved).flatMap(([value, rule]) =>
        rule.couleur || rule.libelle || rule.masquer
          ? [[value, { icon: rule.icone ?? '', color: rule.couleur ?? DEFAULT_COLOR, label: rule.libelle, hidden: rule.masquer }]]
          : [],
      ),
    ),
  )
  const valueName = (value: string) => (boolean ? t(value === 'true' ? 'pvTrue' : 'pvFalse') : value)
  const update = (value: string, patch: Partial<Row>) =>
    setRows((s) => ({ ...s, [value]: { icon: '', color: DEFAULT_COLOR, ...(s[value] ?? {}), ...patch } }))
  const badge = rendering !== 'icone_texte'
  const iconMap: Record<string, DisplayIcon> = Object.fromEntries((source.icons ?? []).map((i) => [i.code, { label: i.label, svg: i.svg }]))
  // Les valeurs réglables, puis celles qui ont une règle sans y figurer (encore).
  const shown = [...values, ...Object.keys(rows).filter((v) => !values.some((x) => x.value === v)).map((value) => ({ value, hint: '' }))]
  const icons = source.icons
  const apply = () => {
    const valeurs: Record<string, DisplayRule> = {}
    for (const { value } of shown) {
      const row = rows[value]
      if (!row) continue
      const label = row.label?.trim()
      if (row.hidden) {
        // « Ne rien afficher » : la valeur ne montre rien (son libellé est gardé).
        valeurs[value] = { masquer: true, ...(label ? { libelle: label } : {}) }
        continue
      }
      // En « icône + texte », une règle sans icône n'affiche rien de plus : elle part.
      if (!badge && !row.icon) continue
      const rule: DisplayRule = { ...(saved[value] ?? {}), couleur: row.color }
      delete rule.masquer
      if (row.icon) rule.icone = row.icon
      else delete rule.icone
      if (label) rule.libelle = label
      else delete rule.libelle
      valeurs[value] = rule
    }
    const next: DisplaySettings = { ...(display ?? {}) }
    delete next.valeurs
    delete next.rendu
    // Un booléen garde son rendu écrit : absent, il vaut « badge » à la prochaine ouverture.
    if (rendering !== 'icone_texte' || boolean) next.rendu = rendering
    if (Object.keys(valeurs).length > 0) next.valeurs = valeurs
    onApply(Object.keys(next).length > 0 ? next : undefined)
    onClose()
  }
  return (
    <Dialog title={title} onClose={onClose}>
      <ErrorList messages={source.error ? errorMessages(t, source.error) : []} />
      {icons === undefined && !source.error ? <p className="muted">{t('loading')}</p> : null}
      <p className="muted">{hint}</p>
      <div className="field">
        <span className="field-label">{t('pgRendering')}</span>
        <div role="radiogroup" aria-label={t('pgRendering')} className="pg-segmented">
          {RENDERINGS.map((r) => (
            <button
              key={r}
              type="button"
              role="radio"
              aria-checked={rendering === r}
              className={`pg-seg${rendering === r ? ' active' : ''}`}
              disabled={readOnly}
              onClick={() => setRendering(r)}
            >
              {t(`pgRendering_${r}`)}
            </button>
          ))}
        </div>
      </div>
      {icons === null ? (
        <div className="notice stack">
          <span>{t('cartoDisplayNoIcons')}</span>
          <ErrorList messages={source.createError ? errorMessages(t, source.createError) : []} />
          {source.canCreateIcons && !readOnly && source.onCreateIcons ? (
            <div className="row">
              <BusyButton
                type="button"
                className="btn btn-primary"
                busy={Boolean(source.creatingIcons)}
                busyText={t('cartoDisplayCreateIconsBusy')}
                onClick={source.onCreateIcons}
              >
                {t('cartoDisplayCreateIcons')}
              </BusyButton>
            </div>
          ) : (
            <span className="field-hint">{t('cartoDisplayNoIconsRight')}</span>
          )}
        </div>
      ) : null}
      {shown.length === 0 ? (
        <p className="empty-note">{t('cartoDisplayNoValues')}</p>
      ) : (
        <div className="carto-exhaustive-table">
          <table className="table carto-display-table">
            <thead>
              <tr>
                <th>{t('cartoExhaustiveValue')}</th>
                {boolean ? <th>{t('pgDisplayLabel')}</th> : null}
                <th>{t('cartoDisplayIcon')}</th>
                <th>{t('cartoDisplayColor')}</th>
                {boolean ? <th>{t('pgDisplayHideColumn')}</th> : null}
                <th>{t('cartoDisplayPreview')}</th>
              </tr>
            </thead>
            <tbody>
              {shown.map(({ value, hint: valueHint }) => {
                const row = rows[value] ?? null
                const icon = row && icons ? icons.find((i) => i.code === row.icon) : undefined
                const disabled = readOnly || !icons
                return (
                  <tr key={value}>
                    <td>
                      <span className="mono">{valueName(value)}</span>
                      {valueHint ? <span className="muted small"> — {valueHint}</span> : null}
                    </td>
                    {boolean ? (
                      <td>
                        <input
                          className="input"
                          aria-label={t('pgDisplayLabelOf', { value: valueName(value) })}
                          value={row?.label ?? ''}
                          disabled={readOnly}
                          onChange={(e) => update(value, { label: e.target.value })}
                        />
                      </td>
                    ) : null}
                    <td>
                      <IconPicker
                        label={t('cartoDisplayIconOf', { value })}
                        value={row?.icon ?? ''}
                        icons={icons ?? []}
                        color={row?.color ?? DEFAULT_COLOR}
                        disabled={disabled}
                        onChange={(code) =>
                          setRows((s) => ({
                            ...s,
                            [value]: code ? { icon: code, color: row?.color ?? DEFAULT_COLOR } : badge && row ? { ...row, icon: '' } : null,
                          }))
                        }
                      />
                    </td>
                    <td>
                      <span className="row pv-display-color">
                        <input
                          type="color"
                          className="carto-display-color"
                          aria-label={t('cartoDisplayColorOf', { value })}
                          value={row?.color ?? DEFAULT_COLOR}
                          disabled={disabled || (!row && !badge)}
                          onChange={(e) => setRows((s) => ({ ...s, [value]: { icon: row?.icon ?? '', color: e.target.value } }))}
                        />
                        {row && !disabled ? (
                          <IconButton icon="close" label={t('pgDisplayRemove', { value: valueName(value) })} onClick={() => setRows((s) => ({ ...s, [value]: null }))} />
                        ) : null}
                      </span>
                    </td>
                    {boolean ? (
                      <td>
                        <input
                          type="checkbox"
                          aria-label={t('pgDisplayHide', { value: valueName(value) })}
                          checked={Boolean(row?.hidden)}
                          disabled={readOnly}
                          onChange={(e) => update(value, { hidden: e.target.checked })}
                        />
                      </td>
                    ) : null}
                    <td>
                      {row?.hidden ? (
                        <span className="muted">{t('pgDisplayHidden')}</span>
                      ) : rendering === 'icone_texte' && !(icon && row) ? (
                        <span className="muted">{value}</span>
                      ) : rendering === 'icone_texte' && icon && row ? (
                        <span className="carto-value-shown">
                          <ValueIcon svg={icon.svg} color={row.color} label={icon.label} />
                          {value}
                        </span>
                      ) : (
                        <DisplayIcons icons={iconMap}>
                          <DisplayValue
                            schema={schema?.type === 'array' ? undefined : schema}
                            value={boolean ? value === 'true' : value}
                            display={{
                              rendu: rendering,
                              valeurs: row ? { [value]: { couleur: row.color, ...(row.icon ? { icone: row.icon } : {}), ...(row.label ? { libelle: row.label } : {}) } } : {},
                            }}
                          />
                        </DisplayIcons>
                      )}
                    </td>
                  </tr>
                )
              })}
            </tbody>
          </table>
        </div>
      )}
      {!readOnly ? (
        <div className="row">
          <button type="button" className="btn btn-primary" disabled={!icons} onClick={apply}>
            {t('pgDisplayApply')}
          </button>
          <button type="button" className="btn" onClick={onClose}>
            {t('cancel')}
          </button>
        </div>
      ) : null}
    </Dialog>
  )
}
