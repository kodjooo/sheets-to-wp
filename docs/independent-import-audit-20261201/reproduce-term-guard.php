<?php
define('ABSPATH','/tmp');define('ARRAY_A','ARRAY_A');
function add_action(...$a){}
function do_action(...$a){}
function apply_filters(...$a){return 'pt';}
function get_post_type($id){return 'product';}
function wp_cache_delete(...$a){}
function wp_update_term_count(...$a){}
function is_wp_error($v){return false;}
function rf_term_audit_write($name,$data){$GLOBALS['events'][]=$name;}
class WPML_Terms_Translations{static function set_object_terms_action(...$a){$GLOBALS['original_called']=true;}}
class FakeDB{
 public $term_taxonomy='tt',$term_relationships='tr',$prefix='wp_';
 function prepare($q,...$a){return [$q,$a];}
 function get_row($q,$format){return ['term_id'=>233,'lang'=>'es','trid'=>884];}
 function get_col($q){return [];}
 function query($q){$GLOBALS['queries'][]=$q;return 1;}
}
$wpdb=new FakeDB();$events=[];$queries=[];$relations=[233];$original_called=false;
function wp_set_object_terms($id,$terms,$tax,$append){$GLOBALS['relations']=$terms;return $terms;}
require '/usr/local/sheets-to-wp-racefinder/sheets-to-wp/wordpress/rf-import-attribute-integrity.php';
// В настоящем WordPress action вызывается уже после изменения term_relationships.
rf_import_preserve_term_groups_on_save(7,[233],[233],'pa_running',false,[133]);
echo json_encode(['foreign_relationship_left'=>$relations,'prior_correct_relationship'=>133,'audit'=>$events,'restoration_queries'=>$queries,'original_callback_called'=>$original_called]).PHP_EOL;
