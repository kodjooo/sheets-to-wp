<?php
// Проверяем перехват чужого термина до опасного обработчика WPML.
define('ABSPATH',__DIR__);define('ARRAY_A','ARRAY_A');
function add_action(...$a){}
function do_action(...$a){}
function wp_cache_delete(...$a){}
function wp_update_term_count(...$a){}
function get_post_type($id){return 'product';}
function apply_filters(...$a){return 'pt';}
function is_wp_error($v){return false;}
function rf_term_audit_write(...$a){$GLOBALS['audit'][]=$a;}
class WPML_Terms_Translations {static function set_object_terms_action(...$args){$GLOBALS['original'][]=$args;}}
class DB {public $term_taxonomy='tt',$term_relationships='tr',$prefix='wp_';function query($q){return 1;}public $missing=false;function prepare($q,...$a){return [$q,$a];}function get_row($q,$f){$id=$q[1][0];return ['term_id'=>$id,'lang'=>$id===133?'pt':'es','trid'=>884];}function get_col($q){return $this->missing?[]:[133];}}
$wpdb=new DB();$original=[];$audit=[];$assigned=[];
function wp_set_object_terms($id,$terms,$tax,$append){$GLOBALS['assigned'][]=$terms;rf_import_preserve_term_groups_on_save($id,$terms,$terms,$tax,$append,[]);return $terms;}
require __DIR__.'/../wordpress/rf-import-attribute-integrity.php';
function check($condition){if(!$condition)throw new RuntimeException('Ошибка защиты языковых групп');}
rf_import_preserve_term_groups_on_save(7,[233],[233],'pa_running',false,[]);
check($assigned===[[133]] && count($original)===0);
$original=[];$assigned=[];$wpdb->missing=true;
rf_import_preserve_term_groups_on_save(7,[233],[233],'pa_running',false,[]);
check(!$original && !$assigned && end($audit)[0]==='term_save_unresolved');
rf_import_preserve_term_groups_on_save(7,[133],[133],'pa_running',false,[]);
check(count($original)===1);
echo "Editor term group guard passed\n";
