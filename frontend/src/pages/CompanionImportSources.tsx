import { useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { api } from '../apiClient'
import { globalCapabilities } from '../spaceCapabilities'
import type { CompanionImportSource, CompanionImportSources as Sources } from '../apiClient'
import { errorMessages } from '../errors'
import { BusyButton } from '../components/BusyButton'
import { CreateButton, CreatePanel } from '../components/CreatePanel'
import { ErrorList } from '../components/ErrorList'
import { useSession } from '../hooks'

// « Import par URL », section du back-office des compagnons, juste avant les rôles. Gael :
// « url import. dedans on peut ajouter des fichiers sur des repos qui pointent sur une
// toc. en faisant ajouter un utilisateur peut ajouter une toc. par défaut tu met notre
// nouveau fichier dedans ». Une TOC (`toc.yml`) liste des rôles et des skills ; les
// boutons « Importer » des sections Rôles et Skills lisent toutes les TOC de cette liste.
// Ici, on ne fait que tenir la liste : rien n'est lu ni importé.
// Lecture : companions:read ; ajout et retrait : companions:write.

const QUERY_KEY = ['companion-import-sources']

export function CompanionImportSources() {
  const { t } = useTranslation()
  const queryClient = useQueryClient()
  const readOnly = !globalCapabilities(useSession().data).includes('companions:write')
  const list = useQuery({ queryKey: QUERY_KEY, queryFn: api.getCompanionImportSources })
  const [adding, setAdding] = useState(false)
  const [notice, setNotice] = useState('')
  const sources = list.data?.sources ?? []
  const remove = useMutation({
    mutationFn: (source: CompanionImportSource) => api.deleteCompanionImportSource(source.id),
    onSuccess: async (_done, source) => {
      // L'URL retirée reste lisible dans l'avis : on peut la recopier pour la remettre.
      setNotice(t('companionImportRemoved', { url: source.url, language: source.language }))
      await queryClient.invalidateQueries({ queryKey: QUERY_KEY })
    },
    onError: async () => {
      await queryClient.invalidateQueries({ queryKey: QUERY_KEY })
    },
  })
  const failure = list.error ?? remove.error
  const title = t('companionImportTitle')
  return (
    <section className="panel stack" aria-label={title}>
      <div className="panel-head">
        <h2 className="carto-detail-title">{title}</h2>
        {!readOnly && list.data ? (
          <CreateButton
            open={adding}
            onOpen={() => {
              setNotice('')
              remove.reset()
              setAdding(true)
            }}
          >
            {t('companionImportAdd')}
          </CreateButton>
        ) : null}
      </div>
      <p className="muted small">{t('companionImportIntro')}</p>
      <ErrorList messages={failure ? errorMessages(t, failure) : []} />
      {notice ? (
        <p role="status" className="info-note">
          {notice}
        </p>
      ) : null}
      {adding && list.data ? (
        <SourceForm
          sources={list.data}
          onAdded={async () => {
            setAdding(false)
            setNotice(t('companionImportAdded'))
            await queryClient.invalidateQueries({ queryKey: QUERY_KEY })
          }}
          onCancel={() => setAdding(false)}
        />
      ) : null}
      {sources.length > 0 ? (
        <div className="table-wrap">
          <table className="table">
            <thead>
              <tr>
                <th>{t('companionImportUrl')}</th>
                <th>{t('companionImportLanguage')}</th>
                {!readOnly ? <th>{t('colActions')}</th> : null}
              </tr>
            </thead>
            <tbody>
              {sources.map((source) => (
                <tr key={source.id}>
                  <td>
                    <code className="companion-import-url">{source.url}</code>
                  </td>
                  <td>
                    <code>{source.language}</code>
                  </td>
                  {!readOnly ? (
                    <td>
                      <BusyButton
                        type="button"
                        className="btn btn-sm btn-danger"
                        busy={remove.isPending && remove.variables?.id === source.id}
                        busyText={t('companionImportRemoveBusy')}
                        disabled={remove.isPending}
                        onClick={() => {
                          setNotice('')
                          remove.mutate(source)
                        }}
                      >
                        {t('companionImportRemove')}
                      </BusyButton>
                    </td>
                  ) : null}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      ) : list.data ? (
        <div className="empty-note">{t('companionImportEmpty')}</div>
      ) : null}
    </section>
  )
}

/** Ajout d'une TOC : son URL et la langue des fichiers à y lire. */
function SourceForm({
  sources,
  onAdded,
  onCancel,
}: {
  sources: Sources
  onAdded: () => void | Promise<void>
  onCancel: () => void
}) {
  const { t } = useTranslation()
  const [url, setUrl] = useState('')
  const [language, setLanguage] = useState(sources.languages[0] ?? '')
  const add = useMutation({
    mutationFn: () => api.addCompanionImportSource({ url, language }),
    onSuccess: () => onAdded(),
  })
  return (
    <CreatePanel title={t('companionImportAddTitle')} onCancel={onCancel}>
      <form
        className="stack"
        onSubmit={(e) => {
          e.preventDefault()
          add.mutate()
        }}
      >
        <ErrorList messages={add.error ? errorMessages(t, add.error) : []} />
        <div className="form-grid">
          <div className="field">
            <label className="field-label" htmlFor="companion-import-url">
              {t('companionImportUrl')}
            </label>
            <input
              id="companion-import-url"
              className="input"
              type="url"
              autoComplete="off"
              placeholder="https://raw.githubusercontent.com/…/toc.yml"
              maxLength={sources.limits.url}
              value={url}
              onChange={(e) => setUrl(e.target.value)}
            />
            <span className="field-hint">{t('companionImportUrlHint')}</span>
          </div>
          <div className="field">
            <label className="field-label" htmlFor="companion-import-language">
              {t('companionImportLanguage')}
            </label>
            <select
              id="companion-import-language"
              className="select"
              value={language}
              onChange={(e) => setLanguage(e.target.value)}
            >
              {sources.languages.map((code) => (
                <option key={code} value={code}>
                  {code}
                </option>
              ))}
            </select>
            <span className="field-hint">{t('companionImportLanguageHint')}</span>
          </div>
        </div>
        <div className="actions">
          <BusyButton
            type="submit"
            className="btn btn-primary"
            busy={add.isPending}
            busyText={t('companionImportAddBusy')}
            disabled={!url.trim()}
          >
            {t('companionImportAddConfirm')}
          </BusyButton>
        </div>
      </form>
    </CreatePanel>
  )
}
