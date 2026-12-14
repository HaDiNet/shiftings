'use strict';
(() => {
  document.addEventListener('DOMContentLoaded', initialize);

  function initialize() {
    const selectShiftOrgModal = document.getElementById('selectShiftOrgModal');
    selectShiftOrgModal.addEventListener('show.bs.modal', (event) => {
      // Button that triggered the modal
      const button = event.relatedTarget;
      // Extract info from data-bs-* attributes
      document.getElementById('id_action_date').value = button.getAttribute('data-bs-date');
    });
  }
})();
