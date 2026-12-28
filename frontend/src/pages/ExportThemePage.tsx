import { useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { api } from '../apiClient'
import { globalCapabilities } from '../spaceCapabilities'
import type { ExportTheme } from '../apiClient'
import { errorMessages } from '../errors'
import { BusyButton } from '../components/BusyButton'
import { ErrorList } from '../components/ErrorList'
import { EditsChangedElsewhere } from '../components/EditsChangedElsewhere'
import { useFormEdits } from '../formEdits'
import { PageHeader, PageMain, SettingsCrumb } from '../components/PageHeader'
import { useSession } from '../hooks'
import { UnsavedProvider, useUnsaved } from '../referentiels/unsaved'

// « Couleurs des exports » (Gael, 08/12/2026 : « ajoute un paramétrage des couleurs de
// mermaid pour les exports ; par défaut reprends le thème d'Ossie Studio »). Une couleur
// laissée au thème d'Ossie le suit ; « Revenir au thème d'Ossie » efface tous les
// changements. Lecture : settings:read ; modification : settings:write.
//
// Seules les couleurs changées ici sont gardées à part de la lecture (`useFormEdits`, cause B
// du ticket a4bc300a) : une relecture ne remplace plus la saisie, et une couleur changée
// ailleurs que l'on n'a pas touchée suit la lecture.

const NO_COLORS: Record<string, string> = {}

const GENERAL = ['node_fill', 'node_text', 'line', 'label_background', 'label_text', 'frame_fill', 'frame_border'] as const
const LAYERS = [
  'layer_strategy',
  'layer_business',
  'layer_application',
  'layer_technology',
  'layer_physical',
  'layer_implementation',
  'layer_motivation',
  'layer_other',
] as const

export function ExportThemePage() {
  // Garde de sortie (ticket 2 de l'epic « Ne jamais perdre une saisie ») : sans ce registre,
  // `useUnsaved` ne déclare rien.
  return (
    <UnsavedProvider>
      <ExportThemeScreen />
    </UnsavedProvider>
  )
}

function ExportThemeScreen() {
  const { t } = useTranslation()
  const session = useSession()
  const canWrite = globalCapabilities(session.data).includes('settings:write')
  const queryClient = useQueryClient()
  const theme = useQuery({ queryKey: ['export-theme', 'mermaid'], queryFn: api.getMermaidTheme })
  const form = useFormEdits(theme.data?.colors ?? NO_COLORS)
  const colors = form.values
  const [notice, setNotice] = useState('')
  const done = (data: ExportTheme, message: string) => {
    queryClient.setQueryData(['export-theme', 'mermaid'], data)
    setNotice(message)
  }
  const save = useMutation({
    // Le thème part entier (la route le remplace) : la dernière lecture, les couleurs
    // changées ici par-dessus.
    mutationFn: async () => {
      const sent = form.sending()
      const data = await api.setMermaidTheme({ ...theme.data?.colors, ...sent } as Record<string, string>)
      return { data, sent }
    },
    onSuccess: ({ data, sent }) => {
      done(data, t('exportThemeSaved'))
      form.settle(sent)
    },
  })
  const reset = useMutation({
    mutationFn: api.resetMermaidTheme,
    onSuccess: (data) => {
      done(data, t('exportThemeResetDone'))
      form.discard()
    },
  })
  // Chaque geste efface le résultat de l'autre (ticket 3e90f679) : l'erreur d'une mutation
  // reste posée jusqu'à son propre prochain envoi, et s'affichait à côté de la réussite de
  // l'autre geste.
  const startGesture = (other: typeof save | typeof reset) => {
    setNotice('')
    other.reset()
  }
  const error = theme.error ?? save.error ?? reset.error
  const defaults = theme.data?.defaults ?? {}
  const dirty = form.dirty
  useUnsaved(
    'export-theme',
    { label: t('exportThemeTitle'), dirty: canWrite && dirty, saveable: true, saving: save.isPending },
    () => {
      startGesture(reset)
      return save.mutateAsync()
    },
    form.discard,
  )

  const field = (key: string) => (
    <label key={key} className="export-theme-field">
      <input
        type="color"
        value={colors[key] ?? '#000000'}
        disabled={!canWrite}
        aria-label={t(`exportTheme_${key}`)}
        onChange={(e) => {
          setNotice('')
          form.set(key, e.target.value)
        }}
      />
      <span className="export-theme-name">{t(`exportTheme_${key}`)}</span>
      <code className="export-theme-value">{colors[key]}</code>
      {colors[key] !== defaults[key] ? <span className="export-theme-changed">{t('exportThemeChanged')}</span> : null}
    </label>
  )

  return (
    <PageMain>
      <PageHeader breadcrumb={<SettingsCrumb />} title={t('exportThemeTitle')} subtitle={t('exportThemeIntro')} />
      <ErrorList messages={error ? errorMessages(t, error) : []} />
      <EditsChangedElsewhere show={form.changedElsewhere.length > 0 && !save.isPending} onReload={form.discard} />
      {notice ? (
        <div className="banner" role="status">
          {notice}
        </div>
      ) : null}
      {theme.data ? (
        <div className="page-body stack">
          <section className="panel stack" aria-label={t('exportThemeGeneral')}>
            <h2 className="carto-detail-title">{t('exportThemeGeneral')}</h2>
            <div className="export-theme-grid">{GENERAL.map(field)}</div>
          </section>
          <section className="panel stack" aria-label={t('exportThemeLayers')}>
            <h2 className="carto-detail-title">{t('exportThemeLayers')}</h2>
            <p className="muted small">{t('exportThemeLayersHint')}</p>
            <div className="export-theme-grid">{LAYERS.map(field)}</div>
          </section>
          <section className="panel stack" aria-label={t('exportThemePreview')}>
            <h2 className="carto-detail-title">{t('exportThemePreview')}</h2>
            <Preview colors={colors} />
          </section>
          {canWrite ? (
            <div className="row">
              <BusyButton
                type="button"
                className="btn btn-primary"
                disabled={!dirty}
                busy={save.isPending}
                busyText={t('exportThemeBusy')}
                onClick={() => {
                  startGesture(reset)
                  save.mutate()
                }}
              >
                {t('exportThemeSave')}
              </BusyButton>
              <BusyButton
                type="button"
                className="btn"
                disabled={(theme.data.changed.length === 0 && !dirty) || reset.isPending}
                busy={reset.isPending}
                busyText={t('exportThemeBusy')}
                onClick={() => {
                  startGesture(save)
                  reset.mutate()
                }}
              >
                {t('exportThemeReset')}
              </BusyButton>
            </div>
          ) : null}
        </div>
      ) : null}
    </PageMain>
  )
}

/** Deux blocs reliés, dessinés comme Mermaid les rendra avec ces couleurs. */
function Preview({ colors }: { colors: Record<string, string> }) {
  const { t } = useTranslation()
  const box = (x: number, layer: string, name: string, type: string) => (
    <g>
      <rect x={x} y={34} width={150} height={56} rx={4} fill={colors.node_fill} stroke={colors[layer]} strokeWidth={2} />
      <text x={x + 75} y={58} textAnchor="middle" fill={colors.node_text} fontSize={13} fontWeight={600}>
        {name}
      </text>
      <text x={x + 75} y={76} textAnchor="middle" fill={colors.node_text} fontSize={10}>
        {type}
      </text>
    </g>
  )
  return (
    <svg viewBox="0 0 470 120" className="export-theme-preview" role="img" aria-label={t('exportThemePreview')}>
      <rect x={4} y={6} width={462} height={108} rx={6} fill={colors.frame_fill} stroke={colors.frame_border} />
      {box(24, 'layer_application', 'CRM', t('exportThemeSampleApp'))}
      {box(296, 'layer_business', t('exportThemeSampleProcessName'), t('exportThemeSampleProcess'))}
      <line x1={174} y1={62} x2={290} y2={62} stroke={colors.line} strokeWidth={2} />
      <polygon points="290,57 296,62 290,67" fill={colors.line} />
      <rect x={203} y={52} width={58} height={20} rx={3} fill={colors.label_background} />
      <text x={232} y={66} textAnchor="middle" fill={colors.label_text} fontSize={11}>
        {t('exportThemeSampleFlow')}
      </text>
    </svg>
  )
}
