import { useMemo, useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { api } from '../apiClient'
import type { ParsingPlugin, PluginParamItem } from '../apiClient'
import { errorMessages } from '../errors'
import { ErrorList } from '../components/ErrorList'
import { EditsChangedElsewhere } from '../components/EditsChangedElsewhere'
import { useFormEdits } from '../formEdits'
import { UnsavedProvider, useUnsaved } from '../referentiels/unsaved'

export function ParsingPluginsPage() {
  // Garde de sortie (ticket 2 de l'epic « Ne jamais perdre une saisie ») : chaque paramètre
  // déclare sa saisie. Sans ce registre, `useUnsaved` ne déclare rien.
  return (
    <UnsavedProvider>
      <ParsingPluginsScreen />
    </UnsavedProvider>
  )
}

function ParsingPluginsScreen() {
  const { t } = useTranslation()
  const [messages, setMessages] = useState<string[]>([])
  const [notice, setNotice] = useState('')
  const plugins = useQuery({ queryKey: ['parsing-plugins'], queryFn: api.listParsingPlugins })

  return (
    <main>
      <div className="page-head">
        <div>
          <h1 className="page-title">{t('parsingPluginsTitle')}</h1>
          <p className="page-sub">{t('parsingPluginsSubtitle')}</p>
        </div>
      </div>
      <ErrorList messages={messages} />
      {notice ? <p role="status">{notice}</p> : null}
      <div className="stack">
        {(plugins.data?.plugins ?? []).map((plugin) => (
          <PluginPanel
            key={plugin.id}
            plugin={plugin}
            onSaved={(msg) => setNotice(msg)}
            onError={(msgs) => setMessages(msgs)}
          />
        ))}
      </div>
    </main>
  )
}

function PluginPanel({
  plugin,
  onSaved,
  onError,
}: {
  plugin: ParsingPlugin
  onSaved: (notice: string) => void
  onError: (messages: string[]) => void
}) {
  const { t } = useTranslation()
  return (
    <div className="panel">
      <div className="row" style={{ justifyContent: 'space-between' }}>
        <div>
          <strong>{plugin.label}</strong>
          <span className="muted mono small" style={{ marginLeft: 8 }}>
            {plugin.id} · {plugin.version}
          </span>
        </div>
        <span className="pill">
          {plugin.cible}
        </span>
      </div>
      <p className="muted mono small">
        {t('colGlobs')} : {plugin.globs.join(', ')}
      </p>
      {plugin.parametres.length > 0 ? (
        <table className="table">
          <thead>
            <tr>
              <th>{t('colParam')}</th>
              <th>{t('colValue')}</th>
              <th aria-label={t('colActions')} />
            </tr>
          </thead>
          <tbody>
            {plugin.parametres.map((param) => (
              <ParamRow
                key={param.slug}
                pluginId={plugin.id}
                pluginLabel={plugin.label}
                param={param}
                onSaved={() => onSaved(t('paramSaved'))}
                onError={onError}
              />
            ))}
          </tbody>
        </table>
      ) : (
        <p className="muted">{t('pluginNoParams')}</p>
      )}
    </div>
  )
}

function ParamRow({
  pluginId,
  pluginLabel,
  param,
  onSaved,
  onError,
}: {
  pluginId: string
  pluginLabel: string
  param: PluginParamItem
  onSaved: () => void
  onError: (messages: string[]) => void
}) {
  const { t } = useTranslation()
  const queryClient = useQueryClient()
  // La saisie est gardée à part de la lecture (`useFormEdits`, cause B du ticket a4bc300a) :
  // une relecture des greffons ne la remplace plus, ni au retour d'un enregistrement.
  const read = useMemo(() => ({ value: param.value }), [param.value])
  const form = useFormEdits(read)
  const value = form.values.value

  const save = useMutation({
    mutationFn: async () => {
      const sent = form.sending()
      await api.setPluginParam(pluginId, param.slug, sent.value ?? param.value)
      return sent
    },
    onSuccess: async (sent) => {
      onSaved()
      await queryClient.invalidateQueries({ queryKey: ['parsing-plugins'] })
      form.settle(sent)
    },
    onError: (err) => onError(errorMessages(t, err)),
  })
  useUnsaved(
    `parsing-plugin:${pluginId}:${param.slug}`,
    { label: `${pluginLabel} · ${param.label}`, dirty: form.dirty, saveable: true, saving: save.isPending },
    () => save.mutateAsync(),
    form.discard,
  )

  return (
    <tr>
      <td>
        <strong>{param.label}</strong>
        <div className="muted small">
          {param.doc}
        </div>
        <div className="muted mono small">
          {param.slug} · {param.type}
        </div>
      </td>
      <td>
        <input
          className="input mono"
          style={{ maxWidth: 200 }}
          aria-label={param.label}
          value={value}
          onChange={(e) => form.set('value', e.target.value)}
        />
        <EditsChangedElsewhere show={form.changedElsewhere.length > 0 && !save.isPending} onReload={form.discard} />
      </td>
      <td>
        <button
          type="button"
          className="btn btn-sm btn-primary"
          disabled={save.isPending || value === param.value}
          onClick={() => save.mutate()}
        >
          {t('saveValue')}
        </button>
      </td>
    </tr>
  )
}
