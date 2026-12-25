// SPDX-License-Identifier: MIT
pragma solidity ^0.8.20;

contract Boveda {
    mapping(address => uint256) public saldos;
    uint256 public totalDepositado;

    modifier transaccionValida(uint256 monto) {
        require(monto > 0, "El monto debe ser mayor a cero");
        require(saldos[msg.sender] >= monto, "Saldo insuficiente");
        _;
    }

    function retirar(uint256 monto) external transaccionValida(monto) {
        // 1. REQUIRE: Validamos lo que pide el usuario. Es normal que alguien se equivoque.
        // require(monto > 0, "El monto debe ser mayor a cero");
        // require(saldos[msg.sender] >= monto, "Saldo insuficiente");

        // Actualizamos el estado
        saldos[msg.sender] -= monto;
        totalDepositado -= monto;

        // 2. ASSERT: Invariante interna. El contrato NUNCA debería tener menos ETH
        // que la suma de lo que dicen los registros internos. Si esto falla, hay un bug grave.
        assert(address(this).balance >= totalDepositado);

        (bool exito, ) = msg.sender.call{value: monto}("");
        require(exito, "Fallo la transferencia");
    }
}
