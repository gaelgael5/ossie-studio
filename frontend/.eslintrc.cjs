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
  ignorePatterns: ['dist', 'node_modules', '.eslintrc.cjs'],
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
