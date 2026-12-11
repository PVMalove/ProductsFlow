import pytest

from scripts.ci_matrix import MEMBERS, SERVICES, select_targets


def test_select_targets_keeps_an_independent_service() -> None:
    assert select_targets(["backend/services/catalog-service/src/api/main.py"]) == {
        "members": ["catalog-service"],
        "services": ["catalog-service"],
        "has_backend_changes": True,
    }


def test_select_targets_propagates_kernel_domain_to_all_dependents() -> None:
    result = select_targets(["backend/libs/kernel-domain/src/kernel_domain/entity.py"])
    assert "kernel-domain" in result["members"]
    assert "kernel-platform" in result["members"]
    assert "persistence-postgres" in result["members"]
    assert "contracts-grpc" not in result["members"]
    assert result["services"] == list(SERVICES)
    assert result["has_backend_changes"] is True


def test_select_targets_expands_transitive_contract_dependencies() -> None:
    result = select_targets(
        ["backend/libs/contracts-grpc/src/contracts_grpc/money.proto"]
    )
    assert result["members"] == [
        "contracts-grpc",
        "messaging-rabbitmq",
        "order-contracts",
        "identity-service",
        "catalog-service",
        "support-service",
        "inventory-service",
        "payment-service",
        "order-service",
        "storefront-service",
    ]


def test_select_targets_ignores_changes_outside_backend() -> None:
    assert select_targets(["docs/architecture.md"]) == {
        "members": [],
        "services": [],
        "has_backend_changes": False,
    }


@pytest.mark.parametrize(
    "path",
    [
        "backend/docker-compose.prod.yml",
        "backend/pyproject.toml",
        "backend/scripts/ci_matrix.py",
    ],
)
def test_select_targets_falls_back_to_every_member_for_shared_infrastructure(
    path: str,
) -> None:
    assert select_targets([path]) == {
        "members": list(MEMBERS),
        "services": list(SERVICES),
        "has_backend_changes": True,
    }


@pytest.mark.parametrize(
    "service",
    ["inventory-service", "payment-service", "order-service", "storefront-service"],
)
def test_select_targets_runs_commerce_service_checks(service: str) -> None:
    result = select_targets([f"backend/services/{service}/src/api/http/main.py"])

    assert result["members"] == [service]
    assert result["services"] == [service]
