// SPDX-License-Identifier: MIT
pragma solidity >=0.5.0 <0.8.0;

// Contrato de prueba para la traducción de modificadores Solidity -> C.
// Cada modificador y cada función ejercita una forma distinta; los comentarios
// dicen qué comprobar en el .c generado.
// Solo usa uint / bool (los tipos del TYPE_MAP). Las secciones 1 a 4 no usan
// require/assert, así se pueden probar antes de traducirlos.
contract Modifiers {
    uint total;
    uint last;
    uint calls;
    bool locked;
    bool abierto;

    // ==================================================================
    // 1. MODIFICADORES SIN PARÁMETROS
    // ==================================================================

    // Solo prólogo (código antes de "_;")
    modifier marca() {
        calls += 1;
        _;
    }

    // Solo epílogo (código después de "_;")
    modifier conEpilogo() {
        _;
        calls += 1;
    }

    // Prólogo y epílogo (el patrón de nonReentrant, sin require)
    modifier bloqueo() {
        locked = true;
        _;
        locked = false;
    }

    // Variable local del modificador que sobrevive a la ejecución del cuerpo
    modifier conLocal() {
        uint antes = total;
        _;
        if (total < antes) {
            total = antes;
        }
    }

    // "_;" dentro de un if: el cuerpo solo se ejecuta si se cumple la condición
    modifier soloSiBloqueado() {
        if (locked) {
            _;
        }
    }

    // Dos "_;": el cuerpo se ejecuta dos veces
    modifier repetido() {
        _;
        _;
    }

    // "_;" dentro de un bucle
    modifier enBucle() {
        for (uint i = 0; i < 2; i++) {
            _;
        }
    }

    // ==================================================================
    // 2. MODIFICADORES CON PARÁMETROS
    // ==================================================================

    // Parámetro usado DESPUÉS del cuerpo
    modifier conParametro(uint minimo) {
        _;
        if (total < minimo) {
            total = minimo;
        }
    }

    // Mismo nombre de parámetro que el de las funciones que lo usan (x).
    // Si solc se queja de sombreado, renómbralo a "y".
    modifier mismoNombre(uint x) {
        _;
        last = x;
    }

    // Parámetro booleano que decide si corre el cuerpo
    modifier condicional(bool activo) {
        if (activo) {
            _;
        }
    }

    // El argumento depende de estado que el CUERPO modifica: debe valer lo que
    // valía al entrar, no lo que vale después del cuerpo.
    modifier conservaMitad(uint minimo) {
        _;
        if (total < minimo) {
            total = minimo;
        }
    }

    // ==================================================================
    // 3. FUNCIONES: UN MODIFICADOR
    // ==================================================================

    // 1. Control: sin modificador (no debe generar envoltorio ni _body)
    function sinMod(uint x) public {
        total = x;
    }

    // 2. Solo prólogo
    function unPrologo(uint x) public marca {
        total = x;
    }

    // 3. Solo epílogo
    function unEpilogo(uint x) public conEpilogo {
        total = x;
    }

    // 4. Prólogo y epílogo
    function conBloqueo(uint x) public bloqueo {
        total = x;
    }

    // 5. Variable local del modificador
    function conLocalFn(uint x) public conLocal {
        total = x;
    }

    // 6. "_;" dentro de un if
    function enCondicion(uint x) public soloSiBloqueado {
        total = x;
    }

    // 7. Cuerpo ejecutado dos veces
    function sumarDoble() public repetido {
        total += 1;
    }

    // 8. Cuerpo dentro de un bucle
    function sumarEnBucle() public enBucle {
        total += 1;
    }

    // 9. Argumento constante
    function parametroConstante(uint x) public conParametro(10) {
        total = x;
    }

    // 10. Argumento que usa un parámetro de la función
    function parametroDeFuncion(uint x) public conParametro(x * 2) {
        total = x;
    }

    // 11. Parámetro del modificador con el mismo nombre que el de la función
    function mismoNombreFn(uint x) public mismoNombre(x + 1) {
        total = x;
    }

    // 12. Argumento booleano tomado del estado
    function soloSiActivo(uint x) public condicional(locked) {
        total = x;
    }

    // 13. Argumento evaluado una sola vez, al entrar (total / 2 al principio)
    function retirarMitad(
        uint amount
    ) public conservaMitad(total / 2) returns (uint) {
        if (amount <= total) {
            total -= amount;
        }
        return total;
    }

    // ==================================================================
    // 4. FUNCIONES: MODIFICADORES ENCADENADOS Y RETORNOS
    // ==================================================================

    // 14. Dos modificadores: el orden de ejecución es marca, cuerpo-envuelto, y
    //     el epílogo de conEpilogo va justo después del cuerpo
    function dosModificadores(uint x) public marca conEpilogo {
        total = x;
    }

    // 15. Tres modificadores, uno con parámetro que usa la función
    function tresModificadores(uint x) public marca bloqueo conParametro(x) {
        total = x;
    }

    // 16. Un retorno con nombre + return anticipado: el epílogo del modificador
    //     debe ejecutarse igual
    function retiro(uint amount) public bloqueo returns (uint nuevo) {
        if (amount > total) {
            return total;
        }
        total -= amount;
        nuevo = total;
    }

    // 17. Un retorno sin nombre
    function unRetorno(uint x) public conEpilogo returns (uint) {
        return x + 1;
    }

    // 18. Dos retornos con nombre, asignados sin return (struct ret_*)
    function par(uint x) public bloqueo returns (uint a, bool ok) {
        a = x;
        ok = x > 0;
    }

    // 19. Dos retornos sin nombre (campos _0 y _1)
    function sinNombre(uint x) public conEpilogo returns (uint, uint) {
        return (x, x + 1);
    }

    // 20. Dos retornos con nombre y return anticipado con tupla
    function anticipadoVarios(uint x) public bloqueo returns (uint a, bool ok) {
        if (x == 0) {
            return (0, false);
        }
        a = x;
        ok = true;
    }

    // 21. Varios modificadores + varios retornos
    function variosYVarios(
        uint x
    ) public marca bloqueo conEpilogo returns (uint, uint) {
        return (x, total);
    }

    // ==================================================================
    // 5. LLAMADAS A FUNCIONES CON MODIFICADORES
    //    Una llamada interna debe pasar por el envoltorio, no por el _body.
    // ==================================================================

    // 22. Llamada con un retorno y desestructuración de dos retornos
    function llamador(uint x) public returns (uint) {
        uint r = retiro(x);
        (uint a, bool ok) = par(x);
        if (ok) {
            return a + r;
        }
        return r;
    }

    // 23. Llamada a una función void con modificadores desde otra
    function llamadorVoid(uint x) public {
        conBloqueo(x);
        unPrologo(x + 1);
    }

    // ==================================================================
    // 6. MODIFICADORES CON require (necesitan traducir require/assert)
    //    require(c) -> __CPROVER_assume(c) o un chequeo de revert.
    // ==================================================================

    modifier soloSiAbierto() {
        require(abierto);
        _;
    }

    modifier minimoSaldo(uint m) {
        require(total >= m);
        _;
    }

    modifier noReentrante() {
        require(!locked);
        locked = true;
        _;
        locked = false;
    }

    // 24. require como prólogo
    function conRequire(uint x) public soloSiAbierto {
        total = x;
    }

    // 25. require con parámetro y un retorno
    function retirarConMinimo(uint x) public minimoSaldo(x) returns (uint) {
        total -= x;
        return total;
    }

    // 26. nonReentrant real: require, prólogo y epílogo
    function conNoReentrante(uint x) public noReentrante {
        total = x;
    }

    // ==================================================================
    // 7. CASOS LÍMITE (comentados a propósito)
    //    Descomenta uno a la vez. No estoy seguro de que compilen en todas las
    //    versiones de solc de este rango, así que no los dejé activos.
    // ==================================================================

    // Modificador SIN "_;": el cuerpo nunca se ejecuta. El generador debe emitir
    // el envoltorio igual, sin llamada al _body.
    //
    // modifier sinPlaceholder {
    //     calls += 1;
    // }
    // function conSinPlaceholder(uint x) public sinPlaceholder {
    //     total = x;
    // }

    // "return;" dentro del propio modificador (sale del modificador y se salta
    // el cuerpo). El traductor lo deja como TODO.
    //
    // modifier salidaTemprana {
    //     if (total == 0) {
    //         return;
    //     }
    //     _;
    // }
    // function conSalidaTemprana(uint x) public salidaTemprana {
    //     total = x;
    // }
}
