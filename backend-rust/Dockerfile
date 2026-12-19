FROM rust:1.91.1-bookworm@sha256:c1e5f19e773b7878c3f7a805dd00a495e747acbdc76fb2337a4ebf0418896b33 AS build
ENV RUSTUP_TOOLCHAIN=1.91.1
WORKDIR /app/backend-rust
COPY backend-rust/Cargo.toml backend-rust/Cargo.lock backend-rust/rust-toolchain.toml ./
COPY contracts/openapi.json /app/contracts/openapi.json
COPY backend/app/schemas/email_tlds.json /app/backend/app/schemas/email_tlds.json
COPY backend-rust/src ./src
RUN --mount=type=cache,target=/usr/local/cargo/registry \
    --mount=type=cache,target=/app/backend-rust/target \
    cargo build --locked --release \
    && cp target/release/eventkit-backend /usr/local/bin/eventkit-backend

FROM debian:12.13-slim@sha256:67b30a61dc87758f0caf819646104f29ecbda97d920aaf5edc834128ac8493d3 AS runtime
RUN groupadd --gid 10001 eventkit \
    && useradd --no-create-home --uid 10001 --gid eventkit eventkit
COPY --from=build /usr/local/bin/eventkit-backend /usr/local/bin/eventkit-backend
WORKDIR /app
USER eventkit
EXPOSE 8000
ENTRYPOINT ["eventkit-backend"]
