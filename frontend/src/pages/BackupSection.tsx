import { useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { api, BACKUP_URL } from '../apiClient'
import { BusyButton } from '../components/BusyButton'
import { ErrorList } from '../components/ErrorList'
import { PageHeader, PageMain, SettingsCrumb } from '../components/PageHeader'
import { errorMessages } from '../errors'
import { RestoreSection } from './RestoreSection'

// « Sauvegarde » des Réglages (epic 83f763af, ticket 4bd30611). Gael, 16/12/2026 : « un
// backup qui dans un premier temps va se lancer à la main et downloader en zip sur le poste
// de l'utilisateur ».
//
// Le téléchargement part d'un formulaire POST, pas d'un appel de l'écran : l'archive peut
// peser plusieurs Go, et seul le navigateur l'écrit sur le disque au fil de l'eau ; un appel
// la garderait entière en mémoire. Une erreur pendant cette navigation s'afficherait en JSON
// brut : l'écran demande d'abord si une sauvegarde tourne déjà.
export function BackupSection() {
  const { t } = useTranslation()
  const form = useRef<HTMLFormElement>(null)
  const [checking, setChecking] = useState(false)
  const [error, setError] = useState<unknown>(null)
  const [notice, setNotice] = useState('')

  const start = async () => {
    setError(null)
    setNotice('')
    setChecking(true)
    try {
      const status = await api.backupStatus()
      if (status.running) {
        setNotice(t('backupRunning'))
        return
      }
      form.current?.submit()
      setNotice(t('backupStarted'))
    } catch (err) {
      setError(err)
    } finally {
      setChecking(false)
    }
  }

  return (
    <PageMain>
      <PageHeader breadcrumb={<SettingsCrumb />} title={t('backupTitle')} subtitle={t('backupIntro')} />
      <ErrorList messages={error ? errorMessages(t, error) : []} />
      {notice ? (
        <div className="banner" role="status">
          {notice}
        </div>
      ) : null}
      <div className="page-body stack">
        <section className="panel stack" aria-label={t('backupTitle')}>
          <p>{t('backupContent')}</p>
          {/* Piège 16 : l'archive contient tous les comptes. */}
          <p className="muted">{t('backupPersonalData')}</p>
          <p className="muted">{t('backupMasterKey')}</p>
          <form ref={form} method="post" action={BACKUP_URL} hidden aria-hidden="true" />
          <div className="row">
            <BusyButton
              type="button"
              className="btn btn-primary"
              busy={checking}
              busyText={t('backupChecking')}
              onClick={() => void start()}
            >
              {t('backupDownload')}
            </BusyButton>
          </div>
        </section>
        <RestoreSection />
      </div>
    </PageMain>
  )
}
