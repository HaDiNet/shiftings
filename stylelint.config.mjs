export default {
  extends: ['stylelint-config-standard'],
  rules: {
    // Allow BEM-style class names such as `.search-bar__input`.
    'selector-class-pattern': [
      '^[a-z][a-z0-9]*(-[a-z0-9]+)*(__[a-z0-9]+(-[a-z0-9]+)*)?(--[a-z0-9]+(-[a-z0-9]+)*)?$',
      { message: 'Expected class selector to be kebab-case or BEM' },
    ],
    // Our stylesheets override Bootstrap; selector order follows the components, not specificity.
    'no-descending-specificity': null,
  },
};
