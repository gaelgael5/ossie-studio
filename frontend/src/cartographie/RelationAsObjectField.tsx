import { useTranslation } from 'react-i18next'

// Case « Voir comme un objet dans les recherches » de la fiche d’un type de relation (ticket
// 09a64d56). Gael, 16/12/2026 : « dans la fenêtre de recherche je voudrais que les flux soient
// vus comme des objets […] je veux aller dans le type et cocher un bouton ». Le réglage est la
// clé `x-as-object` du schéma du type : il s’enregistre avec le reste du type, et appartient au
// type (publié avec lui, dans son historique Git), jamais au navigateur.

/** La clé du schéma du type qui porte le réglage. */
export const AS_OBJECT_KEY = 'x-as-object'

interface Props {
  id: string
  checked: boolean
  onChange: (checked: boolean) => void
  readOnly?: boolean
}

export function RelationAsObjectField({ id, checked, onChange, readOnly = false }: Props) {
  const { t } = useTranslation()
  return (
    <section className="panel stack carto-relation-as-object" aria-label={t('cartoAsObject')}>
      <label className="row" htmlFor={id}>
        <input id={id} type="checkbox" checked={checked} disabled={readOnly} onChange={(e) => onChange(e.target.checked)} />
        {t('cartoAsObject')}
      </label>
      <p className="muted small">{t('cartoAsObjectHint')}</p>
    </section>
  )
}
