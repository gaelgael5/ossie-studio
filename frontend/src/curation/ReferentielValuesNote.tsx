import { useTranslation } from 'react-i18next'
import type { ReferentielValuesCheck } from '../apiClient'

// Les valeurs que raw déclare pour une propriété liée, comparées au référentiel
// (ticket 4cbb5f50) : valeurs absentes du référentiel en avertissement, valeurs du
// référentiel jamais utilisées en information. Recalculé à chaque lecture, donc
// après chaque collecte.

const SHOWN = 10

function listed(values: string[]): string {
  return values.length > SHOWN ? `${values.slice(0, SHOWN).join(', ')}…` : values.join(', ')
}

export function ReferentielValuesNote({ check }: { check: ReferentielValuesCheck }) {
  const { t } = useTranslation()
  if (check.missing.length === 0 && check.unused.length === 0) {
    return <span className="small muted">{t('refValuesOk', { count: check.declared.length })}</span>
  }
  return (
    <>
      {check.missing.length > 0 ? (
        <span className="small text-warn">
          {t('refValuesMissing', { count: check.missing.length, values: listed(check.missing) })}
        </span>
      ) : null}
      {check.unused.length > 0 ? (
        <span className="small muted">
          {t('refValuesUnused', { count: check.unused.length, values: listed(check.unused) })}
        </span>
      ) : null}
    </>
  )
}
