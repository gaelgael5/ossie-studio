import i18n from 'i18next'
import { initReactI18next } from 'react-i18next'
import { fr } from './locales/fr'
import { en } from './locales/en'
import { cultureOf, detectCulture, rememberCulture } from './culture'

export const SUPPORTED_LANGUAGES = ['fr', 'en'] as const
export type Language = (typeof SUPPORTED_LANGUAGES)[number]

// La langue de l'interface se déduit de la culture de l'utilisateur (ticket 27392178) :
// i18next garde la culture (`fr-CH`) comme langue et charge la traduction de sa langue
// (`fr`) ; une langue non traduite retombe sur l'anglais pour les textes. Culture de
// départ : celle mémorisée dans le navigateur, sinon l'ancienne langue mémorisée, sinon
// celle du navigateur, sinon `fr-FR` (voir `culture.ts`).
void i18n.use(initReactI18next).init({
  resources: { fr, en },
  lng: detectCulture(),
  supportedLngs: [...SUPPORTED_LANGUAGES],
  nonExplicitSupportedLngs: true,
  fallbackLng: 'en',
  load: 'languageOnly',
  interpolation: { escapeValue: false },
})

// Une culture choisie est mémorisée dans le navigateur.
i18n.on('languageChanged', (lng) => {
  const culture = cultureOf(lng)
  if (culture && culture === lng) rememberCulture(culture)
})

export default i18n
