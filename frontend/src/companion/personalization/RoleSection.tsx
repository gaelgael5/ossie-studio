import { useTranslation } from 'react-i18next'
import type { SectionProps } from './sections'

// Section « Rôle » de la personnalisation (ticket 89ec7140 ; Gael : « Un utilisateur
// choisit un rôle. Dans sa page de personnalisation il voit en lecture seule le rôle
// qu'il a choisi »). On choisit librement dans le catalogue (libellé et description de
// chaque rôle) ; les consignes du rôle choisi sont montrées en lecture seule.
//
// Les consignes sont du texte (un prompt en Markdown), montré tel quel dans une zone
// de texte en lecture seule : jamais rendu en HTML. C'est exactement ce que le
// compagnon reçoit.

export function RoleSection({ data, draft, onChange }: SectionProps) {
  const { t } = useTranslation()
  const title = t('companionPersonalizationRoleTitle')
  // Un rôle absent du catalogue (supprimé par un administrateur) vaut « aucun rôle ».
  const selected = data.roles.find((r) => r.id === draft.role_id) ?? null
  return (
    <section className="page-section stack" aria-label={title}>
      <div className="section-head">
        <h2 className="section-title">{title}</h2>
      </div>
      <p className="muted small">{t('companionPersonalizationRoleIntro')}</p>
      {data.roles.length === 0 ? (
        <div className="empty-note">{t('companionPersonalizationRolesEmpty')}</div>
      ) : (
        <div className="panel stack">
          {selected ? null : <p className="info-note">{t('companionPersonalizationRoleInvite')}</p>}
          <fieldset className="fieldset stack-tight">
            <legend className="field-label">{t('companionPersonalizationRoleLegend')}</legend>
            <label className="check">
              <input
                type="radio"
                name="companion-role"
                value=""
                checked={selected === null}
                onChange={() => onChange({ role_id: null })}
              />
              <span>
                {t('companionPersonalizationRoleNone')}
                <span className="muted small"> — {t('companionPersonalizationRoleNoneHint')}</span>
              </span>
            </label>
            {data.roles.map((role) => (
              <label key={role.id} className="check">
                <input
                  type="radio"
                  name="companion-role"
                  value={role.id}
                  checked={role.id === selected?.id}
                  onChange={() => onChange({ role_id: role.id })}
                />
                <span>
                  {role.label}
                  {role.description ? <span className="muted small"> — {role.description}</span> : null}
                </span>
              </label>
            ))}
          </fieldset>
          {selected === null ? null : selected.instructions ? (
            <div className="field">
              <label className="field-label" htmlFor="companion-role-instructions-view">
                {t('companionPersonalizationRoleInstructions', { label: selected.label })}
              </label>
              <textarea
                id="companion-role-instructions-view"
                // Aspect d'un champ verrouillé : on voit qu'il ne se modifie pas.
                className="textarea mono input-locked"
                // À la hauteur du texte, dans des bornes ; au-delà, il défile.
                rows={Math.min(16, Math.max(3, selected.instructions.split('\n').length + 1))}
                // Lecture seule : le texte reste sélectionnable et défilable.
                readOnly
                value={selected.instructions}
              />
            </div>
          ) : (
            <p className="muted">{t('companionPersonalizationRoleNoInstructions', { label: selected.label })}</p>
          )}
        </div>
      )}
    </section>
  )
}
