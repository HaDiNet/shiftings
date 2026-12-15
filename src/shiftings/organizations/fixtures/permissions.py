membership_type_permissions: dict[int, list[str]] = {
    2: [
        'see_members',
        'see_statistics',
        'edit_events',
        'edit_shift_templates',
        'edit_shifts',
        'remove_others_from_shifts',
        'add_non_members_to_shifts',
        'add_members_to_shifts',
        'participate_in_shift',
    ],
    3: ['see_members', 'see_statistics', 'edit_shifts', 'add_members_to_shifts', 'participate_in_shift'],
}
