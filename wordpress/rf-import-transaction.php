<?php
// Вложенные операции не должны неявно коммитить внешнюю транзакцию импортёра.
if (!defined('ABSPATH')) { exit; }
function rf_import_transaction_begin() {
    global $wpdb;
    $nested=(bool)$wpdb->get_var('SELECT @@in_transaction');
    $name='rf_import_'.bin2hex(random_bytes(6));
    if ($wpdb->query($nested?'SAVEPOINT '.$name:'START TRANSACTION')===false) {
        throw new RuntimeException('Could not start an import transaction');
    }
    return ['nested'=>$nested,'name'=>$name];
}
function rf_import_transaction_end($transaction,$commit) {
    global $wpdb;
    $query=$transaction['nested']
        ? ($commit?'RELEASE SAVEPOINT ':'ROLLBACK TO SAVEPOINT ').$transaction['name']
        : ($commit?'COMMIT':'ROLLBACK');
    if ($wpdb->query($query)===false) {throw new RuntimeException('Could not finish an import transaction');}
    if ($transaction['nested']&&!$commit) {$wpdb->query('RELEASE SAVEPOINT '.$transaction['name']);}
}
