import { useEffect } from 'react'
import { useQuery } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router'
import { api } from '../apiClient'

/** Le nom de l'application : celui réglé par l'administrateur (Réglages › Paramètres,
 * Gael, 10/12/2026), sinon « Ossie Studio » traduit. Tant que la réponse n'est pas là, ou
 * si elle échoue, le nom par défaut s'affiche : la barre ne reste jamais vide. */
export function useAppTitle(): string {
  const { t } = useTranslation()
  const title = useQuery({ queryKey: ['app-title'], queryFn: api.getAppTitle, staleTime: 5 * 60_000 })
  return title.data?.title || t('appName')
}

/**
 * Marque de l'application : le pictogramme « une ligne et ses trois stations »
 * suivi du nom. Partagée par la nav connectée et la barre d'avant connexion,
 * pour que la marque soit la même partout. Couleurs et lettrage : styles.css.
 *
 * `home` : la marque mène à l'accueil. C'est le seul chemin vers l'accueil de la barre
 * connectée (Gael, 11/12/2026 : l'entrée « Accueil » du menu de la personne est retirée,
 * « je voudrais que ce raccourci soit sur la partie en haut à gauche »). Pas avant
 * connexion : l'accueil y renvoie de toute façon à la page de connexion.
 */
export function Brand({ home = false }: { home?: boolean }) {
  const { t } = useTranslation()
  const appTitle = useAppTitle()
  // L'onglet du navigateur suit le nom ici, parce que la marque est présente sur chaque
  // écran, connecté ou non ; index.html ne porte que le nom d'avant le chargement.
  useEffect(() => {
    document.title = appTitle
  }, [appTitle])
  const mark = (
    <>
      <svg className="brand-mark" viewBox="0 0 26 18" aria-hidden="true" focusable="false">
        <path d="M3 14h8l6-10h6" />
        <circle cx="3" cy="14" r="2.4" />
        <circle cx="11" cy="14" r="2.4" />
        <circle className="brand-mark-end" cx="23" cy="4" r="2.4" />
      </svg>
      <span className="topnav-brand-name">{appTitle}</span>
    </>
  )
  return home ? (
    <Link to="/" className="topnav-brand topnav-brand-link" title={t('home')}>
      {mark}
    </Link>
  ) : (
    <span className="topnav-brand">{mark}</span>
  )
}
