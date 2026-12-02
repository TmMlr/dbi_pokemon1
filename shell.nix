{ pkgs ? import <nixpkgs> { } }:
pkgs.mkShell {
  packages = [
    (pkgs.python3.withPackages (ps: [ ps.pymongo ps.playwright ]))
    pkgs.chromium
    pkgs.just
    pkgs.k6
    pkgs.prettier
    pkgs.ruff
  ];
}
