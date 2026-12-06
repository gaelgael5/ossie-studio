import { useTranslation } from 'react-i18next'
import type { EnumMember } from '../apiClient'

/**
 * Membres d'une énumération collectés par les parseurs de code (ticket a972e813) :
 * nom, valeur, description. Un seul tableau pour l'Explorateur raw, la Curation et
 * le domaine, pour que les trois écrans disent la même chose du même objet.
 */
export function EnumMembersTable({ members, label }: { members: EnumMember[]; label: string }) {
  const { t } = useTranslation()
  return (
    <div className="table-wrap">
      <table className="table" aria-label={label}>
        <thead>
          <tr>
            <th>{t('enumColName')}</th>
            <th>{t('enumColValue')}</th>
            <th>{t('enumColDescription')}</th>
          </tr>
        </thead>
        <tbody>
          {members.map((m) => (
            <tr key={m.name}>
              <td className="mono">{m.name}</td>
              {/* Pas de valeur : le code n'en écrit pas (valeur implicite, jamais
                  déduite par le parseur) — un tiret, pas un « 0 » inventé. */}
              <td className="mono">
                {m.value === undefined || m.value === null ? (
                  <span className="muted">—</span>
                ) : (
                  String(m.value)
                )}
              </td>
              <td>{m.description || <span className="muted">—</span>}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  )
}
