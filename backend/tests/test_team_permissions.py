"""Role-permission regression tests for team management endpoints."""
import pytest


def login(client, email):
    response = client.post(
        "/api/v1/auth/login",
        json={"email": email, "password": "testpass"},
    )
    assert response.status_code == 200, response.text
    return {"X-CSRF-Token": response.cookies["kitcheniq_csrf"]}


def create_member(client, headers, email, role="Staff"):
    return client.post(
        "/api/v1/users",
        headers=headers,
        json={
            "email": email,
            "full_name": f"Test {role}",
            "role": role,
            "password": "TeamMember2026",
            "is_active": True,
        },
    )


def test_owner_can_create_staff_and_manager_but_not_another_owner(
    client, seed_test_data
):
    headers = login(client, "owner_a@test.com")

    staff = create_member(client, headers, "new-staff@test.com", "Staff")
    manager = create_member(client, headers, "new-manager@test.com", "Manager")
    second_owner = create_member(client, headers, "second-owner@test.com", "Owner")

    assert staff.status_code == 201, staff.text
    assert staff.json()["role"] == "Staff"
    assert manager.status_code == 201, manager.text
    assert manager.json()["role"] == "Manager"
    assert second_owner.status_code == 403
    assert second_owner.json()["detail"] == "Cannot create an Owner account."


def test_manager_can_create_staff_but_not_manager_or_owner(client, seed_test_data):
    headers = login(client, "manager_a@test.com")

    staff = create_member(client, headers, "manager-created-staff@test.com", "Staff")
    manager = create_member(client, headers, "manager-created-manager@test.com", "Manager")
    owner = create_member(client, headers, "manager-created-owner@test.com", "Owner")

    assert staff.status_code == 201, staff.text
    assert manager.status_code == 403
    assert manager.json()["detail"] == "Only Owners can create Manager accounts."
    assert owner.status_code == 403


def test_staff_can_read_team_and_audit_logs_but_cannot_mutate_team(
    client, seed_test_data
):
    headers = login(client, "staff_a@test.com")

    assert client.get("/api/v1/users", headers=headers).status_code == 200
    assert client.get("/api/v1/users/audit-logs", headers=headers).status_code == 200
    assert create_member(client, headers, "staff-created@test.com").status_code == 403

    manager_id = seed_test_data["manager_a"].id
    update = client.patch(
        f"/api/v1/users/{manager_id}",
        headers=headers,
        json={"full_name": "Unauthorized Change"},
    )
    delete = client.delete(f"/api/v1/users/{manager_id}", headers=headers)
    assert update.status_code == 403
    assert delete.status_code == 403


def test_manager_cannot_manage_other_managers_or_change_staff_roles(
    client, seed_test_data
):
    headers = login(client, "manager_a@test.com")
    owner_headers = login(client, "owner_a@test.com")
    created = create_member(client, owner_headers, "second-manager@test.com", "Manager")
    assert created.status_code == 201, created.text
    manager_id = created.json()["id"]
    staff_id = seed_test_data["staff_a"].id

    manage_manager = client.patch(
        f"/api/v1/users/{manager_id}",
        headers=headers,
        json={"full_name": "Attempted Manager Edit"},
    )
    change_staff_role = client.patch(
        f"/api/v1/users/{staff_id}",
        headers=headers,
        json={"role": "Manager"},
    )
    delete_manager = client.delete(f"/api/v1/users/{manager_id}", headers=headers)

    assert manage_manager.status_code == 403
    assert change_staff_role.status_code == 403
    assert delete_manager.status_code == 403


def test_owner_can_change_staff_role_and_manage_manager(client, seed_test_data):
    headers = login(client, "owner_a@test.com")
    staff_id = seed_test_data["staff_a"].id
    manager_id = seed_test_data["manager_a"].id

    promoted = client.patch(
        f"/api/v1/users/{staff_id}",
        headers=headers,
        json={"role": "Manager"},
    )
    updated_manager = client.patch(
        f"/api/v1/users/{manager_id}",
        headers=headers,
        json={"full_name": "Owner Updated Manager"},
    )

    assert promoted.status_code == 200, promoted.text
    assert promoted.json()["role"] == "Manager"
    assert updated_manager.status_code == 200, updated_manager.text
    assert updated_manager.json()["full_name"] == "Owner Updated Manager"


def test_primary_owner_cannot_be_promoted_or_demoted(client, seed_test_data):
    headers = login(client, "owner_a@test.com")
    owner_id = seed_test_data["owner_a"].id

    promote = client.patch(
        f"/api/v1/users/{seed_test_data['staff_a'].id}",
        headers=headers,
        json={"role": "Owner"},
    )
    demote = client.patch(
        f"/api/v1/users/{owner_id}",
        headers=headers,
        json={"role": "Manager"},
    )

    assert promote.status_code == 403
    assert demote.status_code == 400
    assert demote.json()["detail"] == "Cannot demote the primary Owner role."


def test_team_management_rejects_invalid_roles_and_self_deactivation(
    client, seed_test_data
):
    headers = login(client, "owner_a@test.com")
    invalid_create = create_member(client, headers, "invalid-role@test.com", "Chef")
    invalid_update = client.patch(
        f"/api/v1/users/{seed_test_data['staff_a'].id}",
        headers=headers,
        json={"role": "Chef"},
    )
    self_deactivation = client.patch(
        f"/api/v1/users/{seed_test_data['owner_a'].id}",
        headers=headers,
        json={"is_active": False},
    )

    assert invalid_create.status_code == 400
    assert invalid_update.status_code == 400
    assert self_deactivation.status_code == 400


def test_manager_can_delete_staff_but_cannot_delete_self(client, seed_test_data):
    headers = login(client, "manager_a@test.com")
    created = create_member(client, headers, "deletable-staff@test.com")
    assert created.status_code == 201, created.text
    staff_id = created.json()["id"]

    deleted = client.delete(f"/api/v1/users/{staff_id}", headers=headers)
    self_delete = client.delete(
        f"/api/v1/users/{seed_test_data['manager_a'].id}",
        headers=headers,
    )

    assert deleted.status_code == 204
    assert self_delete.status_code == 400


def test_team_endpoints_do_not_allow_cross_organization_user_management(
    client, seed_test_data
):
    headers = login(client, "owner_a@test.com")
    foreign_owner_id = seed_test_data["owner_b"].id

    update = client.patch(
        f"/api/v1/users/{foreign_owner_id}",
        headers=headers,
        json={"full_name": "Cross-organization attempt"},
    )
    delete = client.delete(
        f"/api/v1/users/{foreign_owner_id}",
        headers=headers,
    )

    assert update.status_code == 404
    assert delete.status_code == 404
