{ pkgs ? import <nixpkgs> { config.allowUnfree = true; } }:
pkgs.mkShell {
  packages = [ (pkgs.python3.withPackages (ps: [ ps.pymongo ])) pkgs.mongodb-ce pkgs.k6 ];
}
