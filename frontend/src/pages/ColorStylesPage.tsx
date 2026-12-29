import { useId, useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import type { TFunction } from 'i18next'
import { useTranslation } from 'react-i18next'
import { api, type ManagedColorStyle } from '../apiClient'
import {
  OSSIE_COLORS,
  STYLE_NAME_MAX,
  isColor,
  styleProblems,
  tidyColor,
  type StyleColors,
  type StyleInput,
  type StyleProblem,
} from '../colorStyle'
import { BusyButton } from '../components/BusyButton'
import { ColorStylePreview } from '../components/ColorStylePreview'
import { CreateButton, CreatePanel } from '../components/CreatePanel'
import { EditsChangedElsewhere } from '../components/EditsChangedElsewhere'
import { ErrorList } from '../components/ErrorList'
import { PageHeader, PageMain, SettingsCrumb } from '../components/PageHeader'
import { ApiRequestError, errorMessages } from '../errors'
import { useFormEdits } from '../formEdits'
import { useSession } from '../hooks'
import { UnsavedProvider, useUnsaved } from '../referentiels/unsaved'
import { globalCapabilities } from '../spaceCapabilities'

// « Styles de couleur » (Gael, 28/12/2026 : « dans le paramétrage global je veux pouvoir
// avoir plusieurs styles de couleur »). L'administrateur d'un espace en choisit un dans la
// fiche de l'espace (`SpaceColorStyleSection`). Lecture : settings:read ; écriture :
// settings:write. Un défaut de lisibilité se voit pendant la saisie, le serveur le refuse
// de toute façon.

export function ColorStylesPage() {
  // Garde de sortie : sans ce registre, `useUnsaved` ne déclare rien.
  return (
    <UnsavedProvider>
      <ColorStylesScreen />
    </UnsavedProvider>
  )
}

/** Les espaces qui portent un style, en toutes lettres ; vide : aucun. */
function usedBy(t: TFunction, style: ManagedColorStyle): string {
  return [
    ...style.spaces,
    ...(style.hidden_spaces > 0 ? [t('colorStyleHiddenSpaces', { count: style.hidden_spaces })] : []),
  ].join(', ')
}

const NEW = 'new'

function ColorStylesScreen() {
  const { t } = useTranslation()
  const session = useSession()
  const canWrite = globalCapabilities(session.data).includes('settings:write')
  const styles = useQuery({ queryKey: ['color-styles'], queryFn: api.listColorStyles })
  // Un seul formulaire à la fois : ouvrir un autre style perdrait la saisie en cours.
  const [open, setOpen] = useState<string | null>(null)
  const close = () => setOpen(null)
  return (
    <PageMain>
      <PageHeader
        breadcrumb={<SettingsCrumb />}
        title={t('colorStylesTitle')}
        subtitle={t('colorStylesIntro')}
        actions={
          canWrite ? (
            <CreateButton open={open !== null} onOpen={() => setOpen(NEW)}>
              {t('colorStyleNew')}
            </CreateButton>
          ) : null
        }
      />
      <ErrorList messages={styles.error ? errorMessages(t, styles.error) : []} />
      <div className="page-body stack">
        {open === NEW ? (
          <CreatePanel title={t('colorStyleNewTitle')} onCancel={close}>
            <StyleForm onDone={close} />
          </CreatePanel>
        ) : null}
        {styles.data && styles.data.styles.length === 0 ? <div className="empty-note">{t('colorStylesEmpty')}</div> : null}
        <div className="color-style-grid">
          {(styles.data?.styles ?? []).map((style) =>
            open === style.id ? (
              <section key={style.id} className="panel panel-form stack color-style-editing" aria-label={style.name}>
                <StyleForm style={style} onDone={close} />
              </section>
            ) : (
              <StyleCard
                key={style.id}
                style={style}
                canWrite={canWrite}
                locked={open !== null}
                onEdit={() => setOpen(style.id)}
              />
            ),
          )}
        </div>
      </div>
    </PageMain>
  )
}

/** Un style changé se voit partout : sa liste, les espaces qui le portent (donc la page
 * elle-même), et le choix d'un espace. */
function useStylesChanged() {
  const queryClient = useQueryClient()
  return () =>
    Promise.all(
      ['color-styles', 'space-color-style', 'spaces'].map((key) => queryClient.invalidateQueries({ queryKey: [key] })),
    )
}

function StyleCard({
  style,
  canWrite,
  locked,
  onEdit,
}: {
  style: ManagedColorStyle
  canWrite: boolean
  locked: boolean
  onEdit: () => void
}) {
  const { t } = useTranslation()
  const changed = useStylesChanged()
  const remove = useMutation({ mutationFn: () => api.deleteColorStyle(style.id), onSuccess: changed })
  const spaces = usedBy(t, style)
  return (
    <section className="panel stack" aria-label={style.name}>
      <h3 className="panel-title">{style.name}</h3>
      <ColorStylePreview colors={style} />
      <p className="muted small">{spaces ? t('colorStyleUsedBy', { spaces }) : t('colorStyleUnused')}</p>
      {canWrite ? (
        <div className="row">
          <button type="button" className="btn btn-sm" disabled={locked} onClick={onEdit}>
            {t('colorStyleEdit')}
          </button>
          <BusyButton
            type="button"
            className="btn btn-sm btn-danger"
            busy={remove.isPending}
            busyText={t('colorStyleDeleteBusy')}
            onClick={() => {
              const question = spaces
                ? t('colorStyleDeleteUsedConfirm', { name: style.name, spaces })
                : t('colorStyleDeleteConfirm', { name: style.name })
              if (window.confirm(question)) remove.mutate()
            }}
          >
            {t('delete')}
          </BusyButton>
        </div>
      ) : null}
      <ErrorList messages={remove.error ? errorMessages(t, remove.error) : []} />
    </section>
  )
}

const NEW_STYLE: StyleInput = { name: '', ...OSSIE_COLORS }

/** Les défauts nommés par le serveur (un nom déjà pris, surtout) ; vide pour toute autre
 * erreur, montrée en tête du formulaire. */
function serverProblems(error: unknown): StyleProblem[] {
  if (!(error instanceof ApiRequestError) || error.body.error !== 'color_style_invalid') return []
  const fields = error.body.error_args?.fields
  return Array.isArray(fields) ? (fields as StyleProblem[]) : []
}

function StyleForm({ style, onDone }: { style?: ManagedColorStyle; onDone: () => void }) {
  const { t } = useTranslation()
  const id = useId()
  const changed = useStylesChanged()
  const server: StyleInput = style
    ? { name: style.name, bar: style.bar, accent: style.accent, button: style.button }
    : NEW_STYLE
  const form = useFormEdits(server)
  const values = form.values
  const [asked, setAsked] = useState(false)
  const save = useMutation({
    mutationFn: () => {
      const body = { ...server, ...form.sending() }
      return style ? api.updateColorStyle(style.id, body) : api.createColorStyle(body)
    },
    onSuccess: async () => {
      await changed()
      onDone()
    },
  })
  const found = styleProblems(values)
  const refused = serverProblems(save.error)
  // Un nom vide n'est pas encore une faute tant qu'on n'a pas demandé d'enregistrer.
  const shown = [...found.filter((p) => asked || p !== 'name_required'), ...refused.filter((p) => p === 'name_taken')]
  const problem = (field: string) => {
    const first = shown.find((p) => p.startsWith(`${field}_`))
    return first ? t(`colorStyleProblem.${first}`, { max: STYLE_NAME_MAX }) : null
  }
  const set = (field: keyof StyleInput, value: string) => {
    save.reset()
    form.set(field, value)
  }
  useUnsaved(
    'color-style',
    { label: values.name || t('colorStyleNewTitle'), dirty: form.dirty, saveable: found.length === 0, saving: save.isPending },
    () => save.mutateAsync(),
    form.discard,
  )
  // L'aperçu et le sélecteur gardent la dernière couleur connue d'un champ mal écrit.
  const known = (field: keyof StyleColors) => (isColor(values[field]) ? values[field] : server[field])
  const nameProblem = problem('name')
  return (
    <form
      className="stack"
      onSubmit={(e) => {
        e.preventDefault()
        setAsked(true)
        if (found.length === 0) save.mutate()
      }}
    >
      <EditsChangedElsewhere show={!!style && form.changedElsewhere.length > 0 && !save.isPending} onReload={form.discard} />
      <ErrorList messages={save.error && refused.length === 0 ? errorMessages(t, save.error) : []} />
      <div className="field">
        <label className="field-label" htmlFor={`${id}-name`}>
          {t('colorStyleName')}
        </label>
        <input
          id={`${id}-name`}
          className="input"
          value={values.name}
          aria-invalid={nameProblem !== null}
          aria-describedby={nameProblem ? `${id}-name-error` : undefined}
          onChange={(e) => set('name', e.target.value)}
        />
        {nameProblem ? (
          <span id={`${id}-name-error`} className="field-error">
            {nameProblem}
          </span>
        ) : null}
      </div>
      <div className="color-style-fields">
        {(['bar', 'accent', 'button'] as const).map((field) => (
          <ColorField
            key={field}
            label={t(`colorStyleField_${field}`)}
            hint={t(`colorStyleHint_${field}`)}
            value={values[field]}
            picked={known(field)}
            problem={problem(field)}
            onChange={(value) => set(field, value)}
          />
        ))}
      </div>
      <ColorStylePreview colors={{ bar: known('bar'), accent: known('accent'), button: known('button') }} />
      <div className="row">
        <BusyButton
          type="submit"
          className="btn btn-primary"
          busy={save.isPending}
          busyText={t('colorStyleSaveBusy')}
          disabled={!!style && !form.dirty}
        >
          {t('save')}
        </BusyButton>
        {style ? (
          <button type="button" className="btn" onClick={onDone}>
            {t('cancel')}
          </button>
        ) : null}
      </div>
    </form>
  )
}

/** Une couleur : le sélecteur du navigateur, et son code à lire ou à coller. */
function ColorField({
  label,
  hint,
  value,
  picked,
  problem,
  onChange,
}: {
  label: string
  hint: string
  value: string
  picked: string
  problem: string | null
  onChange: (value: string) => void
}) {
  const { t } = useTranslation()
  const id = useId()
  // Un code à moitié tapé n'est pas une faute : elle se dit en quittant le champ.
  const [typing, setTyping] = useState(false)
  const shown = typing && !isColor(value) ? null : problem
  return (
    <div className="field">
      <label className="field-label" htmlFor={id}>
        {label}
      </label>
      <div className="color-style-field">
        <input
          type="color"
          value={picked}
          aria-label={t('colorStylePick', { field: label })}
          onChange={(e) => onChange(e.target.value)}
        />
        <input
          id={id}
          className="input mono"
          value={value}
          maxLength={20}
          spellCheck={false}
          autoComplete="off"
          aria-invalid={shown !== null}
          aria-describedby={`${id}-hint${shown ? ` ${id}-error` : ''}`}
          onFocus={() => setTyping(true)}
          onBlur={() => setTyping(false)}
          onChange={(e) => onChange(tidyColor(e.target.value))}
        />
      </div>
      <span id={`${id}-hint`} className="field-hint">
        {hint}
      </span>
      {shown ? (
        <span id={`${id}-error`} className="field-error">
          {shown}
        </span>
      ) : null}
    </div>
  )
}
