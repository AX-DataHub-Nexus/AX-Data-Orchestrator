# Production KMS (ADR-0012 §6): OpenBao Transit holds the KEK; only the compose network reaches it.
# No auto-unseal on the free setup: after every restart an operator unseals with the Shamir keys (kept off the
# server). Until then every secret read fails closed.
storage "file" {
  path = "/openbao/file"
}

listener "tcp" {
  address     = "0.0.0.0:8200"
  tls_disable = true # plain HTTP inside the compose network only; the port is not published
}

api_addr      = "http://openbao:8200"
disable_mlock = false
ui            = false
