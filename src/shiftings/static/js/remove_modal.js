'use strict';
(() => {
  document.addEventListener('DOMContentLoaded', initialize);

  function initialize() {
    const confirmRemoveModal = document.getElementById('confirmRemoveModal');
    confirmRemoveModal.addEventListener('show.bs.modal', (event) => {
      // Button that triggered the modal
      const button = event.relatedTarget;
      // Extract info from data-bs-* attributes

      const removeObjectPlaceholder1 = document.getElementById('remove_object_placeholder_1');
      const removeObjectPlaceholder2 = document.getElementById('remove_object_placeholder_2');
      const removeSuccessUrl = document.getElementById('id_success_url');
      const removeForm = document.getElementById('id_remove_form');

      removeForm.action = button.getAttribute('data-bs-remove-url');
      removeObjectPlaceholder1.textContent = button.getAttribute('data-bs-remove-name');
      removeObjectPlaceholder2.textContent = button.getAttribute('data-bs-remove-name');
      removeSuccessUrl.value = button.getAttribute('data-bs-success-url');
    });
  }
})();
