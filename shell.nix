{ pkgs ? import <nixpkgs> { } }:
pkgs.mkShell {
  packages = [
    (pkgs.python3.withPackages (ps: [ ps.psycopg ps.pymongo ps.playwright ]))
    pkgs.chromium
    pkgs.just
    pkgs.k6
    pkgs.prettier
    pkgs.ruff
  ];
}
