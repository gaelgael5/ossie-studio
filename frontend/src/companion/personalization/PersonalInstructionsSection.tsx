import { useTranslation } from 'react-i18next'
import type { CompanionPersonalization } from '../../apiClient'
import type { PersonalizationDraft, SectionProps } from './sections'

// Section « Mes consignes » de la personnalisation (ticket 89ec7140 ; Gael : « et peut
// ajouter une personnalisation »). Un prompt en Markdown, saisi dans une zone de texte :
// ce que l'utilisateur écrit est exactement ce que le compagnon reçoit, après les
// consignes du rôle. Vides : acceptées.
//
// Trop longues : refusées avec un message (ici et par le serveur), jamais tronquées —
// d'où l'absence de `maxLength`, qui couperait un texte collé sans le dire.

export function personalInstructionsTooLong(draft: PersonalizationDraft, data: CompanionPersonalization): boolean {
  return draft.personal_instructions.length > data.limits.personal_instructions
}

export function PersonalInstructionsSection({ data, draft, onChange }: SectionProps) {
  const { t } = useTranslation()
  const title = t('companionPersonalizationPersonalTitle')
  const max = data.limits.personal_instructions
  const tooLong = personalInstructionsTooLong(draft, data)
  return (
    <section className="page-section stack" aria-label={title}>
      <div className="section-head">
        <h2 className="section-title">{title}</h2>
      </div>
      <div className="panel stack">
        <div className="field">
          <label className="field-label" htmlFor="companion-personal-instructions">
            {t('companionPersonalizationPersonalLabel')}
          </label>
          <textarea
            id="companion-personal-instructions"
            className="textarea mono"
            rows={10}
            spellCheck
            aria-invalid={tooLong}
            value={draft.personal_instructions}
            onChange={(e) => onChange({ personal_instructions: e.target.value })}
          />
          <span className="field-hint">{t('companionPersonalizationPersonalHint')}</span>
          <span className={`small ${tooLong ? 'text-danger' : 'muted'}`} role={tooLong ? 'alert' : undefined}>
            {tooLong
              ? t('companionPersonalizationTooLong', { max })
              : t('companionPersonalizationCount', { count: draft.personal_instructions.length, max })}
          </span>
        </div>
      </div>
    </section>
  )
}
