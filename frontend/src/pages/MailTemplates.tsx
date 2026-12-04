import { useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { api } from '../apiClient'
import type { MailTemplateState } from '../apiClient'
import { errorMessages } from '../errors'
import { formatDateTime } from '../format'
import { ErrorList } from '../components/ErrorList'

// Consultation des modèles de messages (modèles de messages : aperçu ; Gael : « voir les
// templates que je synchronise »). On choisit une culture d'un message dans une liste
// rangée par message, et on voit le mail tel que le destinataire le verra (onglet
// « Aperçu », rempli côté serveur avec des valeurs d'exemple) ou le modèle tel qu'il est
// poussé dans Listmonk (onglet « Technique »). Lecture seule : rien ne se modifie d'ici.

type Tab = 'preview' | 'technical'
const TABS: Tab[] = ['preview', 'technical']
const TAB_LABEL: Record<Tab, string> = { preview: 'mailTemplateTabPreview', technical: 'mailTemplateTabTechnical' }

/** La clé de traduction du nom d'une culture. */
const LANGUAGE_LABEL: Record<string, string> = { fr: 'french', en: 'english' }

/** Le document montré dans le cadre de l'aperçu. Le cadre est isolé (`sandbox` sans
 *  aucune permission : ni script, ni formulaire, ni fenêtre, ni accès à l'application) ;
 *  `<base target="_blank">` y ajoute que les liens du mail visent une nouvelle fenêtre,
 *  que le cadre interdit : cliquer un lien d'exemple ne mène nulle part. */
export function previewDocument(html: string): string {
  return `<base target="_blank">${html}`
}

export function MailTemplates() {
  const { t, i18n } = useTranslation()
  const list = useQuery({ queryKey: ['mail-templates'], queryFn: api.listMailTemplates })
  // Le modèle choisi, « message/culture » ; vide : aucun.
  const [chosen, setChosen] = useState('')
  const [tab, setTab] = useState<Tab>('preview')
  const [message, language] = chosen.split('/')
  const detail = useQuery({
    queryKey: ['mail-templates', message, language],
    queryFn: () => api.getMailTemplate(message, language),
    enabled: chosen !== '',
  })
  // Un message ou une culture que l'écran ne connaît pas encore garde son nom technique.
  const messageLabel = (slug: string) => t(`mailMessage.${slug}`, { defaultValue: slug })
  const languageLabel = (code: string) => (LANGUAGE_LABEL[code] ? t(LANGUAGE_LABEL[code]) : code)
  const stateLabel = (state: MailTemplateState, syncedAt: string | null) =>
    t(`mailTemplateState.${state}`, { date: syncedAt ? (formatDateTime(syncedAt, i18n.language) ?? syncedAt) : '' })
  const shown = detail.data
  const failure = list.error ?? detail.error
  return (
    <div className="stack">
      <ErrorList messages={failure ? errorMessages(t, failure) : []} />
      <div className="field mail-template-choice">
        <label className="field-label" htmlFor="mail-template">
          {t('mailTemplateChoose')}
        </label>
        <select id="mail-template" className="select" value={chosen} onChange={(e) => setChosen(e.target.value)}>
          <option value="">{t('mailTemplateNone')}</option>
          {(list.data?.messages ?? []).map((m) => (
            <optgroup key={m.message} label={messageLabel(m.message)}>
              {m.templates.map((tpl) => (
                <option key={tpl.language} value={`${m.message}/${tpl.language}`}>
                  {tpl.state === 'synced'
                    ? languageLabel(tpl.language)
                    : t('mailTemplateOptionPending', { language: languageLabel(tpl.language) })}
                </option>
              ))}
            </optgroup>
          ))}
        </select>
      </div>
      {chosen && detail.isPending ? <p className="muted">{t('loading')}</p> : null}
      {chosen && shown ? (
        <div className="stack mail-template">
          {/* La liste fermée ne montre que la culture : le titre dit de quel message il s'agit. */}
          <div className="row">
            <h3 className="panel-title">
              {t('mailTemplateTitle', { message: messageLabel(shown.message), language: languageLabel(shown.language) })}
            </h3>
            <span className={`badge ${shown.state === 'synced' ? 'badge-ok' : 'badge-warn'}`}>
              {stateLabel(shown.state, shown.synced_at)}
            </span>
          </div>
          <div className="tabs mail-template-tabs" role="tablist" aria-label={t('mailTemplateTabs')}>
            {TABS.map((name) => (
              <button
                key={name}
                type="button"
                role="tab"
                aria-selected={tab === name}
                className={`tab${tab === name ? ' active' : ''}`}
                onClick={() => setTab(name)}
              >
                {t(TAB_LABEL[name])}
              </button>
            ))}
          </div>
          <div role="tabpanel" aria-label={t(TAB_LABEL[tab])} className="stack">
            {tab === 'preview' ? (
              <>
                <p className="muted small">{t('mailTemplatePreviewHint')}</p>
                <dl className="ref-import-run-facts">
                  <dt>{t('mailTemplateSubject')}</dt>
                  <dd>{shown.preview.subject}</dd>
                </dl>
                <iframe
                  className="mail-template-frame"
                  title={t('mailTemplatePreviewFrame')}
                  sandbox=""
                  referrerPolicy="no-referrer"
                  srcDoc={previewDocument(shown.preview.html)}
                />
              </>
            ) : (
              <>
                <p className="muted small">{t('mailTemplateTechnicalHint')}</p>
                <dl className="ref-import-run-facts">
                  <dt>{t('mailTemplateListmonkName')}</dt>
                  <dd>
                    <code>{shown.name}</code>
                  </dd>
                  <dt>{t('mailTemplateSubject')}</dt>
                  <dd>{shown.subject}</dd>
                </dl>
                <pre className="code-block mail-template-source" aria-label={t('mailTemplateSource')} tabIndex={0}>
                  {shown.body}
                </pre>
              </>
            )}
          </div>
        </div>
      ) : null}
    </div>
  )
}
