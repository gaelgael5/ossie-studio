import { useTranslation } from 'react-i18next'

// Case « Associable aux sources » de la fiche d’un type (ticket de0043eb, epic 672f74a7). Gael,
// 17/12/2026 : « c est dans la fiche du type que l'on coche que ce type peut être dans la liste
// des types associables aux sources. par contre c est forcement un objet de la catégorie
// composant ou service applicatif ». Le réglage est la clé `x-source-owner` du schéma du type,
// enregistrée avec lui comme `x-as-object` ; la fiche ne propose la case que sur un composant ou
// un service applicatif (`source_owner_allowed`, décidé par le serveur).

/** La clé du schéma du type qui porte le réglage. */
export const SOURCE_OWNER_KEY = 'x-source-owner'

interface Props {
  id: string
  checked: boolean
  onChange: (checked: boolean) => void
  readOnly?: boolean
}

export function SourceOwnerField({ id, checked, onChange, readOnly = false }: Props) {
  const { t } = useTranslation()
  return (
    <section className="panel stack carto-source-owner" aria-label={t('cartoSourceOwner')}>
      <label className="row" htmlFor={id}>
        <input id={id} type="checkbox" checked={checked} disabled={readOnly} onChange={(e) => onChange(e.target.checked)} />
        {t('cartoSourceOwner')}
      </label>
      <p className="muted small">{t('cartoSourceOwnerHint')}</p>
    </section>
  )
}
