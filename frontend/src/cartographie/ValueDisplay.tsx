import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { api } from '../apiClient'
import type { CartoDisplay } from '../apiClient'
import { errorMessages } from '../errors'
import { BusyButton } from '../components/BusyButton'
import { ErrorList } from '../components/ErrorList'
import { Dialog } from './DialogParts'

// Affichage personnalisé d'une propriété contrainte sur un référentiel (ticket 65cacaec,
// Gael : « en fonction de la valeur ajouter une icone spécifique et en couleur »). Les
// icônes viennent du référentiel `icones` de l'espace : leur tracé y est une donnée, on
// en ajoute comme dans n'importe quel référentiel. Le tracé passe par l'attribut `d`
// d'un <path> (jamais du HTML injecté) : une valeur hostile ne peut rien exécuter. Les
// icônes sont pleines (Gael : « que les icones soient pleins ») : remplies de leur
// couleur, règle evenodd pour les découpes.

const DEFAULT_COLOR = '#2563eb'

export function useCartoDisplay(spaceId: string, branchId: string, typeSlug: string) {
  return useQuery({
    queryKey: ['carto-display', spaceId, branchId, typeSlug],
    queryFn: () => api.getCartoDisplay(spaceId, branchId, typeSlug),
    enabled: Boolean(typeSlug),
  })
}

/** L'icône réglée pour cette valeur de la propriété ; null : aucune (ou icône disparue
 *  du référentiel, la valeur s'affiche alors comme avant). */
export function displayOf(
  display: CartoDisplay | undefined,
  property: string,
  value: unknown,
): { svg: string; color: string; label: string } | null {
  if (!display?.icons || value === undefined || value === null || value === '') return null
  const rule = display.rules.find((r) => r.property === property && r.value === String(value))
  const icon = rule ? display.icons.find((i) => i.code === rule.icon) : undefined
  return rule && icon ? { svg: icon.svg, color: rule.color, label: icon.label } : null
}

export function ValueIcon({ svg, color, label, size = 18 }: { svg: string; color: string; label: string; size?: number }) {
  return (
    <svg
      className="carto-value-icon"
      viewBox="0 0 24 24"
      width={size}
      height={size}
      fill={color}
      fillRule="evenodd"
      role="img"
      aria-label={label}
    >
      <title>{label}</title>
      <path d={svg} />
    </svg>
  )
}

type Row = { icon: string; color: string }

/** Le choix d'une icône, les icônes dessinées (Gael, 30/11 : « Il faut les icones dans
 *  le menu sinon compliqué ») : une liste native ne sait montrer que du texte. La grille
 *  s'ouvre dans la cellule, sous le bouton, plutôt qu'en surimpression : le tableau de la
 *  fenêtre défile et rognerait un menu flottant. */
function IconPicker({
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

export function DisplayDialog({
  spaceId,
  branchId,
  typeSlug,
  property,
  propertyTitle,
  readOnly,
  canCreateIcons,
  onClose,
}: {
  spaceId: string
  branchId: string
  typeSlug: string
  property: string
  propertyTitle: string
  readOnly: boolean
  /** Droit d'écrire les référentiels : créer le référentiel d'icônes. */
  canCreateIcons: boolean
  onClose: () => void
}) {
  const { t } = useTranslation()
  const queryClient = useQueryClient()
  const display = useCartoDisplay(spaceId, branchId, typeSlug)
  // La saisie en cours, par valeur ; absente : la règle enregistrée.
  const [edits, setEdits] = useState<Record<string, Row | null>>({})
  const data = display.data
  const target = data?.properties.find((p) => p.property === property)
  const saved = new Map((data?.rules ?? []).filter((r) => r.property === property).map((r) => [r.value, { icon: r.icon, color: r.color }]))
  // Les valeurs du référentiel, puis celles qui ont une règle sans y figurer (encore).
  const values = [
    ...(target?.values ?? []),
    ...[...saved.keys()].filter((v) => !target?.values.some((x) => x.value === v)).map((value) => ({ value, hint: '' })),
  ]
  const rowOf = (value: string): Row | null => (value in edits ? edits[value] : (saved.get(value) ?? null))
  const changed = Object.keys(edits).length > 0
  const invalidate = () => queryClient.invalidateQueries({ queryKey: ['carto-display'] })
  const createIcons = useMutation({
    mutationFn: () => api.createCartoIcons(spaceId, branchId),
    onSuccess: async () => {
      await Promise.all(
        [['carto-display'], ['referentiels'], ['draft'], ['draftChanges']].map((queryKey) => queryClient.invalidateQueries({ queryKey })),
      )
    },
  })
  const save = useMutation({
    mutationFn: () =>
      api.saveCartoDisplay(
        spaceId,
        branchId,
        typeSlug,
        property,
        values.flatMap(({ value }) => {
          const row = rowOf(value)
          return row ? [{ value, icon: row.icon, color: row.color }] : []
        }),
      ),
    onSuccess: async () => {
      await Promise.all([invalidate(), queryClient.invalidateQueries({ queryKey: ['draft'] }), queryClient.invalidateQueries({ queryKey: ['draftChanges'] })])
      setEdits({})
      onClose()
    },
  })
  const icons = data?.icons ?? null
  return (
    <Dialog title={t('cartoDisplayTitle', { name: propertyTitle })} onClose={onClose}>
      <ErrorList messages={display.error ? errorMessages(t, display.error) : []} />
      {display.isPending ? <p className="muted">{t('loading')}</p> : null}
      {data && !target ? <p className="empty-note">{t('cartoDisplayNotLinked')}</p> : null}
      {data && target ? (
        <>
          <p className="muted">{t('cartoDisplayHint', { referentiel: target.referentiel })}</p>
          {icons === null ? (
            <div className="notice stack">
              <span>{t('cartoDisplayNoIcons')}</span>
              <ErrorList messages={createIcons.error ? errorMessages(t, createIcons.error) : []} />
              {canCreateIcons && !readOnly ? (
                <div className="row">
                  <BusyButton
                    type="button"
                    className="btn btn-primary"
                    busy={createIcons.isPending}
                    busyText={t('cartoDisplayCreateIconsBusy')}
                    onClick={() => createIcons.mutate()}
                  >
                    {t('cartoDisplayCreateIcons')}
                  </BusyButton>
                </div>
              ) : (
                <span className="field-hint">{t('cartoDisplayNoIconsRight')}</span>
              )}
            </div>
          ) : null}
          {values.length === 0 ? (
            <p className="empty-note">{t('cartoDisplayNoValues')}</p>
          ) : (
            <div className="carto-exhaustive-table">
              <table className="table carto-display-table">
                <thead>
                  <tr>
                    <th>{t('cartoExhaustiveValue')}</th>
                    <th>{t('cartoDisplayIcon')}</th>
                    <th>{t('cartoDisplayColor')}</th>
                    <th>{t('cartoDisplayPreview')}</th>
                  </tr>
                </thead>
                <tbody>
                  {values.map(({ value, hint }) => {
                    const row = rowOf(value)
                    const icon = row && icons ? icons.find((i) => i.code === row.icon) : undefined
                    const disabled = readOnly || icons === null
                    return (
                      <tr key={value}>
                        <td>
                          <span className="mono">{value}</span>
                          {hint ? <span className="muted small"> — {hint}</span> : null}
                        </td>
                        <td>
                          <IconPicker
                            label={t('cartoDisplayIconOf', { value })}
                            value={row?.icon ?? ''}
                            icons={icons ?? []}
                            color={row?.color ?? DEFAULT_COLOR}
                            disabled={disabled}
                            onChange={(code) =>
                              setEdits((s) => ({ ...s, [value]: code ? { icon: code, color: row?.color ?? DEFAULT_COLOR } : null }))
                            }
                          />
                        </td>
                        <td>
                          <input
                            type="color"
                            className="carto-display-color"
                            aria-label={t('cartoDisplayColorOf', { value })}
                            value={row?.color ?? DEFAULT_COLOR}
                            disabled={disabled || !row}
                            onChange={(e) => row && setEdits((s) => ({ ...s, [value]: { ...row, color: e.target.value } }))}
                          />
                        </td>
                        <td>
                          {icon && row ? (
                            <span className="carto-value-shown">
                              <ValueIcon svg={icon.svg} color={row.color} label={icon.label} />
                              {value}
                            </span>
                          ) : (
                            <span className="muted">{value}</span>
                          )}
                        </td>
                      </tr>
                    )
                  })}
                </tbody>
              </table>
            </div>
          )}
          <ErrorList messages={save.error ? errorMessages(t, save.error) : []} />
          {!readOnly ? (
            <div className="row">
              <BusyButton
                type="button"
                className="btn btn-primary"
                busy={save.isPending}
                busyText={t('cartoDisplaySaveBusy')}
                disabled={!changed || icons === null}
                onClick={() => save.mutate()}
              >
                {t('save')}
              </BusyButton>
              <button type="button" className="btn" onClick={onClose}>
                {t('cancel')}
              </button>
            </div>
          ) : null}
        </>
      ) : null}
    </Dialog>
  )
}
