# contracts-grpc

Python-пакет для области ответственности `ProductsFlow.Contracts.Grpc`.

Общие protobuf-типы и gRPC-контракты Catalog и Identity.

Проверка из `backend/`

```bash
make check pkg=contracts-grpc
make test pkg=contracts-grpc
```

## Генерация protobuf

Из `backend/` запустите компилятор из той же версии grpcio-tools,
что используется для сгенерированных файлов.

```bash
uvx --from 'grpcio-tools==1.86.0' python -m grpc_tools.protoc \
  -I libs/contracts-grpc/src \
  --python_out=libs/contracts-grpc/src \
  --pyi_out=libs/contracts-grpc/src \
  --grpc_python_out=libs/contracts-grpc/src \
  libs/contracts-grpc/src/contracts_grpc/*.proto

uvx --from 'grpcio-tools==1.86.0' python -m grpc_tools.protoc \
  -I libs/order-contracts/src -I libs/contracts-grpc/src \
  --python_out=libs/order-contracts/src \
  --pyi_out=libs/order-contracts/src \
  --grpc_python_out=libs/order-contracts/src \
  libs/order-contracts/src/order_contracts/*.proto
```
