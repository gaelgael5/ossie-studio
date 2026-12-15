module.exports = {
  root: true,
  env: { browser: true, es2020: true },
  extends: [
    'eslint:recommended',
    'plugin:@typescript-eslint/recommended',
    'plugin:react-hooks/recommended',
  ],
  parser: '@typescript-eslint/parser',
  parserOptions: { ecmaVersion: 'latest', sourceType: 'module' },
  plugins: ['@typescript-eslint', 'react-hooks', 'i18next'],
  // Les paquets des bibliothèques PlantUML sont copiés tels quels (empreinte vérifiée).
  ignorePatterns: ['dist', 'node_modules', '.eslintrc.cjs', 'src/plantuml/stdlib/*.min.js'],
  rules: {
    // Contrôle CI : aucune chaîne visible écrite en dur dans un composant.
    // Tout libellé affiché passe par i18n (t()).
    'i18next/no-literal-string': ['error', { mode: 'jsx-text-only' }],
    // Un effet écrit `useEffect(() => appel(), …)` rend la valeur de l'appel ; React la
    // garde comme fonction de nettoyage et l'appelle au tour suivant. Vécu : scrollIntoView
    // rend une promesse dans les navigateurs récents, l'écran du compagnon plantait
    // (« u is not a function »). Corps entre accolades, ou fonction de nettoyage explicite.
    'no-restricted-syntax': [
      'error',
      {
        selector:
          "CallExpression[callee.name=/^use(Layout|Insertion)?Effect$/] > ArrowFunctionExpression:first-child[expression=true][body.type!='ArrowFunctionExpression']",
        message:
          "Effet sans accolades : sa valeur serait prise pour la fonction de nettoyage. Écrire useEffect(() => { … }, deps).",
      },
      // Les listes anti-pub françaises masquent les classes « pub-… » (`.pub-bottom` cachait
      // le bouton Publier) : un nom de classe ne commence jamais par « pub- » ni « pub_ ».
      {
        selector: "JSXAttribute[name.name='className'] Literal[value=/(^|\\s)pub[-_]/]",
        message: "Classe « pub-… » : masquée par les bloqueurs de publicité. Préfixer par « publish- ».",
      },
      {
        selector: "JSXAttribute[name.name='className'] TemplateElement[value.raw=/(^|\\s)pub[-_]/]",
        message: "Classe « pub-… » : masquée par les bloqueurs de publicité. Préfixer par « publish- ».",
      },
    ],
  },
  overrides: [
    {
      // Les tests comparent des libellés traduits en clair : la règle ne s'y
      // applique pas (ce ne sont pas des composants de l'interface).
      files: ['**/*.test.ts', '**/*.test.tsx', 'src/test-setup.ts'],
      rules: { 'i18next/no-literal-string': 'off' },
    },
  ],
}
